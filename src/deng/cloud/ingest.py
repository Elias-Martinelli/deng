"""The cloud ingestion: ask every source, write every answer to the data lake.

The same five sources in the same order as the local ingestion
(deng.ingestion.runner), with the same plans, HTTP clients, retries and
payload contracts - imported from deng.sources, not copied. Only two things
differ, and they are this module:

* **Where an answer goes.** An object in the bucket (deng.cloud.lake) instead
  of a JSONB row. The production path is API -> memory -> bucket; nothing is
  stored on a local disk or in a local database first.
* **Where the planning looks things up.** The lake (deng.cloud.lake_reads)
  instead of the raw views of PostgreSQL.

    1. football-data.org   fixtures, results, teams, standings
    2. openstreetmap.org   stadium coordinates (only clubs not looked up yet)
    3. crest images        club logos (only URLs not stored yet)
    4. open-meteo.com      forecasts for matches inside the 16-day horizon
    5. the-odds-api.com    bookmaker odds, if the credit budget allows

Not in the cloud path: the optional dated team-context CSV and the
FootballDatabase world ranking. Both only feed the wide multi-league training
export (ADR-006), which stays a PostgreSQL product - see ADR-007.

Failure semantics as locally: football and weather answers are validated
completely before the first object of the day is written, so a contract
violation never leaves half a day in the lake; a rerun overwrites whatever a
failed write left. Crests and odds are best effort.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests

from deng.clock import pipeline_now, pipeline_today
from deng.cloud import lake_reads
from deng.cloud.lake import (
    Lake,
    crest_envelope,
    football_envelope,
    football_key,
    forecast_envelope,
    odds_envelope,
    odds_fetch_key,
    odds_request_key,
    url_hash,
    venue_envelope,
)
from deng.cloud.lake_reads import CalendarMatch, VenueCoordinates
from deng.cloud.run_log import RunLog, recorded
from deng.config import Settings
from deng.ingestion.runner import StepResult
from deng.sources import club_crests, contracts, football_data, open_meteo, openstreetmap
from deng.sources import the_odds_api as odds
from deng.sources.http import ApiError, retry_transient

logger = logging.getLogger(__name__)


@dataclass
class CloudContext:
    """Everything a source needs to know about this run."""

    lake: Lake
    logical_date: date
    settings: Settings
    from_samples: bool = False
    # Injected by the tests; a real run uses one session per source.
    session: requests.Session | None = None
    pause_seconds: float | None = None

    def http(self) -> requests.Session:
        """The HTTP session for a source."""
        return self.session or requests.Session()


# --------------------------------------------------------------------------
# 1. football-data.org
# --------------------------------------------------------------------------


def ingest_football(context: CloudContext, run_id: str) -> StepResult:
    """Every daily endpoint (and the configured past seasons) into raw/football_data/."""
    settings = context.settings
    competitions = settings.football_data_competition_list
    if context.from_samples and competitions != ["CL"]:
        raise ValueError(
            "Committed football-data samples contain CL only; set "
            "FOOTBALL_DATA_COMPETITIONS=CL for an offline replay."
        )
    source = football_data.SAMPLE_SOURCE if context.from_samples else football_data.SOURCE
    result = football_data.IngestResult()
    if context.from_samples:
        responses: Any = (
            (football_data.Endpoint(e.name, e.path.format(code="CL"), e.params), response)
            for e, response in football_data.read_sample_endpoints("CL")
        )
    else:
        client = football_data.FootballDataClient(
            api_key=settings.require_football_api_key(),
            base_url=settings.football_data_base_url,
        )
        cached = (
            set()
            if settings.football_data_refresh_history
            else lake_reads.cached_seasons(context.lake, context.logical_date)
        )
        responses = football_data.configured_responses(client, settings, cached, result)

    # Collect and validate first, write afterwards: an answer that breaks its
    # contract stops the run before the first object of the day is written.
    validated: list[tuple[football_data.Endpoint, Any, datetime]] = []
    for endpoint, response in responses:
        contracts.check_football(
            football_data.path_template(endpoint.path), response.payload, endpoint.path
        )
        validated.append((endpoint, response, pipeline_now()))

    for endpoint, response, received_at in validated:
        envelope = football_envelope(
            source=source,
            endpoint=endpoint.path,
            request_params=endpoint.params,
            request_url=response.url,
            ingestion_date=context.logical_date,
            ingested_at=received_at,
            run_id=run_id,
            payload=response.payload,
        )
        put = context.lake.put_answer(
            "football_data",
            context.logical_date,
            football_key(endpoint.path, endpoint.params),
            envelope,
        )
        result.stored += 1
        result.records += envelope["record_count"] or 0
        result.lines.append(
            f"{endpoint.name:<20} {put.action:<9} records={envelope['record_count']} "
            f"hash={put.payload_hash[:12]}"
        )
    return StepResult("football-data.org", result.summary, lines=result.lines)


# --------------------------------------------------------------------------
# 2. OpenStreetMap: stadium coordinates, once per club
# --------------------------------------------------------------------------


def ingest_openstreetmap(context: CloudContext, run_id: str) -> StepResult:
    """Look up every club that has no stored stadium answer (usually none)."""
    clubs = lake_reads.team_catalog(context.lake, context.logical_date)
    plan = openstreetmap.plan_requests(clubs, lake_reads.stored_venue_team_ids(context.lake))
    source = f"{openstreetmap.SOURCE} (sample)" if context.from_samples else openstreetmap.SOURCE
    pause = openstreetmap.PAUSE_SECONDS if context.pause_seconds is None else context.pause_seconds
    session = context.http()
    for index, request in enumerate(plan):
        status, note, payload, url = openstreetmap.resolve(
            request, session, context.from_samples, index, pause
        )
        # One object per club, written as soon as it is known: like the local
        # per-club commit, a later failure keeps what arrived, and the next run
        # only asks for the clubs still missing.
        context.lake.put_answer(
            "osm_venues",
            context.logical_date,
            f"team-{request.team_id}",
            venue_envelope(
                source=source,
                endpoint=openstreetmap.ENDPOINT,
                team_id=request.team_id,
                request_params=request.params(),
                request_url=url,
                ingestion_date=context.logical_date,
                ingested_at=pipeline_now(),
                run_id=run_id,
                review_status=status,
                review_note=note,
                timezone_name=request.timezone,
                payload=payload,
            ),
        )
        logger.info("venue %s (%s): %s", request.team_id, request.team_name, status)
    return StepResult("openstreetmap.org", f"{len(plan)} stadium(s) looked up")


# --------------------------------------------------------------------------
# 3. Crest images: incremental by URL
# --------------------------------------------------------------------------


def ingest_crests(context: CloudContext, run_id: str) -> StepResult:
    """Download every crest whose URL is not stored yet; failures are reported, not raised."""
    if context.from_samples:
        return StepResult("club crests", "skipped: a sample run downloads nothing")
    stored = lake_reads.stored_crest_keys(context.lake)
    session = context.http()
    pause = club_crests.PAUSE_SECONDS if context.pause_seconds is None else context.pause_seconds
    fetched, failed = 0, 0
    missing = [
        club
        for club in lake_reads.team_catalog(context.lake, context.logical_date)
        if club.crest_url and url_hash(club.crest_url) not in stored
    ]
    for index, club in enumerate(missing):
        if index:
            time.sleep(pause)
        key = url_hash(club.crest_url)
        try:
            content_type, body = club_crests.download(session, club.crest_url)
        except (requests.RequestException, ValueError) as exc:
            failed += 1
            logger.warning("crest for team %s not stored: %s", club.team_id, exc)
            continue
        image = context.lake.put_image(key, body, content_type)
        context.lake.put_answer(
            "team_crests",
            context.logical_date,
            key,
            crest_envelope(
                crest_url=club.crest_url,
                team_id=club.team_id,
                content_type=content_type,
                body=body,
                image_object=image,
                ingestion_date=context.logical_date,
                fetched_at=pipeline_now(),
                run_id=run_id,
            ),
        )
        fetched += 1
    return StepResult("club crests", f"{fetched} fetched, {failed} failed")


# --------------------------------------------------------------------------
# 4. Open-Meteo: forecasts inside the horizon, for today only
# --------------------------------------------------------------------------


def plan_forecasts(
    matches: list[CalendarMatch],
    venues: dict[int, VenueCoordinates],
    logical_date: date,
) -> list[open_meteo.ForecastRequest]:
    """One request per resolved venue with an unplayed match inside the horizon.

    The Python twin of open_meteo.plan_requests (SQL over the local raw views):
    same horizon, same grouping per venue, one date range from its first to
    its last match day.
    """
    last_day = logical_date + timedelta(days=open_meteo.HORIZON_DAYS - 1)
    days: dict[int, list[date]] = {}
    for match in matches:
        venue = venues.get(match.home_team_id)
        if (
            match.is_finished
            or not logical_date <= match.match_date <= last_day
            or venue is None
            or venue.review_status != "RESOLVED"
            or venue.latitude is None
            or venue.longitude is None
        ):
            continue
        days.setdefault(match.home_team_id, []).append(match.match_date)
    return [
        open_meteo.ForecastRequest(
            venue_team_id=team_id,
            latitude=venues[team_id].latitude,
            longitude=venues[team_id].longitude,
            start_date=min(match_days),
            end_date=max(match_days),
        )
        for team_id, match_days in sorted(days.items())
    ]


def ingest_weather(context: CloudContext, run_id: str) -> StepResult:
    """Forecasts for the venues that host a match within 16 days - only for today."""
    if not context.from_samples and context.logical_date != pipeline_today():
        return StepResult(
            "open-meteo.com",
            f"skipped: logical date {context.logical_date} is not today ({pipeline_today()}); "
            "a forecast fetched now would not be what was known then",
        )
    matches = lake_reads.match_calendar(context.lake, context.logical_date)
    hosts = {m.home_team_id for m in matches if not m.is_finished}
    venues = lake_reads.venue_coordinates(context.lake, context.logical_date, hosts)
    plan = plan_forecasts(matches, venues, context.logical_date)
    source = "open-meteo.com (sample)" if context.from_samples else "open-meteo.com"
    session = context.http()
    base_url = context.settings.open_meteo_forecast_url

    validated: list[tuple[open_meteo.ForecastRequest, str, dict[str, Any], datetime]] = []
    for request in plan:
        if context.from_samples:
            sample = open_meteo.read_sample(request)
            if sample is None:
                logger.info("no sample forecast for venue %s", request.venue_team_id)
                continue
            url, payload = sample
        else:
            url, payload = retry_transient(
                lambda request=request: open_meteo.fetch_forecast(session, base_url, request)
            )
        contracts.check_open_meteo(
            payload,
            open_meteo.HOURLY_VARIABLES,
            f"{open_meteo.ENDPOINT} venue {request.venue_team_id}",
        )
        # The receipt time is what the leakage guard compares with the kick-off.
        validated.append((request, url, payload, pipeline_now()))

    # All venues of the day after all of them passed - no half-fetched day.
    for request, url, payload, received_at in validated:
        context.lake.put_answer(
            "open_meteo",
            context.logical_date,
            f"venue-{request.venue_team_id}",
            forecast_envelope(
                source=source,
                endpoint=open_meteo.ENDPOINT,
                venue_team_id=request.venue_team_id,
                request_params=request.params(),
                request_url=url,
                ingestion_date=context.logical_date,
                ingested_at=received_at,
                run_id=run_id,
                payload=payload,
            ),
        )
    return StepResult("open-meteo.com", f"{len(validated)}/{len(plan)} venue forecast(s) stored")


# --------------------------------------------------------------------------
# 5. The Odds API: under the credit budget
# --------------------------------------------------------------------------


def watched_kickoffs(matches: list[CalendarMatch], watch_ids: frozenset[int]) -> list[datetime]:
    """Kick-off times the interval rule watches (cf. the_odds_api.watched_kickoffs)."""
    if watch_ids:
        return [m.utc_kickoff for m in matches if m.match_id in watch_ids]
    return [m.utc_kickoff for m in matches if not m.is_finished]


def ingest_odds(context: CloudContext, run_id: str, now: datetime | None = None) -> StepResult:
    """Fetch every configured sport whose budget rule allows it (the_odds_api.plan_fetch)."""
    settings = context.settings
    summaries: list[str] = []
    for sport in settings.odds_api_sport_list:
        request = odds.OddsRequest(
            sport=sport, regions=settings.odds_api_regions, bookmakers=settings.odds_api_bookmakers
        )
        summaries.append(f"{sport}: {_odds_for(context, run_id, request, now)}")
    return StepResult("the-odds-api.com", "; ".join(summaries))


def _odds_for(
    context: CloudContext, run_id: str, request: odds.OddsRequest, now: datetime | None
) -> str:
    settings = context.settings
    if context.from_samples:
        samples = odds.read_samples(request)
        for url, payload, fetched_at in samples:
            _store_odds(context, run_id, request, url, payload, fetched_at, odds.Quota(), True)
        return f"{len(samples)} sample fetch(es) stored"

    now = now or datetime.now(timezone.utc)
    request_key = odds_request_key(request.endpoint, request.params())
    global_fetch_at, last_remaining = lake_reads.odds_state(context.lake)
    last_fetch_at, _ = lake_reads.odds_state(context.lake, request_key)
    # The quota belongs to the account, the cadence to each request: at the
    # reserve only one global daily probe may run (as in the_odds_api.ingest_odds).
    if last_remaining is not None and last_remaining <= settings.odds_quota_reserve:
        last_fetch_at = global_fetch_at
    calendar = lake_reads.match_calendar(context.lake, context.logical_date)
    plan = odds.plan_fetch(
        now=now,
        has_key=bool(settings.odds_api_key.get_secret_value()),
        last_fetch_at=last_fetch_at,
        last_remaining=last_remaining,
        reserve=settings.odds_quota_reserve,
        refresh_minutes=settings.odds_refresh_minutes,
        watch_hours=settings.odds_watch_hours_before_kickoff,
        kickoffs=watched_kickoffs(calendar, settings.odds_watch_match_id_set),
    )
    if not plan.fetch:
        return f"skipped: {plan.reason}"
    url, payload, quota = odds.fetch_odds(
        context.http(),
        settings.odds_api_base_url,
        settings.odds_api_key.get_secret_value(),
        request,
    )
    _store_odds(context, run_id, request, url, payload, now, quota, False)
    left = f", {quota.remaining} credits left" if quota.remaining is not None else ""
    return f"{len(payload)} event(s) stored ({plan.reason}{left})"


def _store_odds(
    context: CloudContext,
    run_id: str,
    request: odds.OddsRequest,
    url: str,
    payload: list[dict[str, Any]],
    fetched_at: datetime,
    quota: odds.Quota,
    sample: bool,
) -> None:
    """One fetch, one object - keyed by its fetch time, so the history is kept."""
    envelope = odds_envelope(
        source=odds.SAMPLE_SOURCE if sample else odds.SOURCE,
        endpoint=request.endpoint,
        request_params=request.params(),
        request_url=url,
        ingestion_date=context.logical_date,
        fetched_at=fetched_at,
        run_id=run_id,
        payload=payload,
        requests_remaining=quota.remaining,
        requests_used=quota.used,
        requests_last=quota.last,
    )
    key = odds_fetch_key(odds_request_key(request.endpoint, request.params()), fetched_at)
    context.lake.put_answer("odds_api", context.logical_date, key, envelope)


# --------------------------------------------------------------------------
# The runner
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CloudStep:
    """One source of the cloud ingestion, in the order it runs."""

    name: str  # what --only takes (the same names as the local ingestion)
    pipeline_name: str  # what the run log calls it
    run: Callable[[CloudContext, str], StepResult]
    best_effort: bool = False


STEPS: tuple[CloudStep, ...] = (
    CloudStep("football", "ingest_football_raw", ingest_football),
    CloudStep("openstreetmap", "ingest_osm_venues", ingest_openstreetmap),
    CloudStep("crests", "fetch_crests", ingest_crests, best_effort=True),
    CloudStep("weather", "ingest_weather", ingest_weather),
    CloudStep("odds", "ingest_odds", ingest_odds, best_effort=True),
)

SOURCE_NAMES = tuple(step.name for step in STEPS)


@dataclass
class IngestSummary:
    """What one cloud ingestion did, source by source."""

    results: list[StepResult] = field(default_factory=list)


def ingest_all(context: CloudContext, run_log: RunLog, only: str | None = None) -> IngestSummary:
    """Run the sources in order; a best-effort source fails softly, the others fail the run.

    Raises:
        ApiError: from a source that is not best effort, after its run has been
            recorded as FAILED.
        ValueError: for a missing API key, before anything was written.
    """
    if only is not None and only not in SOURCE_NAMES:
        raise ValueError(f"unknown source {only!r}; choose from {', '.join(SOURCE_NAMES)}")
    summary = IngestSummary()
    for step in STEPS:
        if only and step.name != only:
            continue
        try:
            with recorded(run_log, step.pipeline_name, context.logical_date) as run:
                result = step.run(context, run.run_id)
                summary.results.append(result)
        except ApiError as exc:
            if not step.best_effort:
                raise
            logger.warning("%s failed (best effort): %s", step.name, exc)
            summary.results.append(StepResult(step.name, f"failed: {exc}", failed=True))
    return summary
