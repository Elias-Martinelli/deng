"""The cloud ingestion (deng.cloud.ingest) against an in-memory bucket.

Claims defended: a sample run writes every source's answers to the lake under
the logical date and records one run per source; a rerun of the same day
leaves the lake as it was; the planning reads find matches, clubs, stadiums
and crests in the lake alone; the weather horizon and the "today only" rule
are the local pipeline's; an answer that breaks its contract leaves no object
of the day behind; and the odds budget rules decide before a credit is spent.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

from deng.clock import replaying
from deng.cloud import lake_reads
from deng.cloud.ingest import (
    CloudContext,
    ingest_all,
    ingest_odds,
    ingest_weather,
    plan_forecasts,
)
from deng.cloud.lake import Lake, MemoryObjectStore
from deng.cloud.lake_reads import CalendarMatch, VenueCoordinates
from deng.cloud.run_log import MemoryRunLog
from deng.config import Settings
from deng.sources.http import ApiError

SAMPLES_DAY = date(2026, 9, 23)


@pytest.fixture
def settings(clean_env, monkeypatch):
    monkeypatch.setenv("FOOTBALL_DATA_COMPETITIONS", "CL")
    return Settings(_env_file=None)


@pytest.fixture
def lake():
    return Lake(MemoryObjectStore(), "test-bucket")


def sample_run(lake: Lake, settings: Settings, log: MemoryRunLog | None = None):
    log = log or MemoryRunLog()
    with replaying(SAMPLES_DAY):
        context = CloudContext(
            lake=lake, logical_date=SAMPLES_DAY, settings=settings, from_samples=True
        )
        return ingest_all(context, log), log


def test_a_sample_run_writes_every_source_to_the_lake_under_the_logical_date(lake, settings):
    summary, log = sample_run(lake, settings)

    assert [r.source for r in summary.results] == [
        "football-data.org",
        "openstreetmap.org",
        "club crests",
        "open-meteo.com",
        "the-odds-api.com",
    ]
    assert len(lake.list_answers("football_data", SAMPLES_DAY)) == 4
    assert len(lake.list_answers("osm_venues", SAMPLES_DAY)) == 36
    assert len(lake.list_answers("odds_api", SAMPLES_DAY)) == 2
    assert lake.list_answers("team_crests") == []  # a sample run downloads nothing
    assert [status for _, status, _ in log.runs] == ["SUCCESS"] * 5
    # Every answer names the run that wrote it.
    football_runs = {
        run.run_id for run, _, _ in log.runs if run.pipeline_name.startswith("ingest_f")
    }
    for obj in lake.list_answers("football_data"):
        assert lake.read_answer(obj)["run_id"] in football_runs


def test_a_rerun_of_the_same_day_leaves_the_lake_as_it_was(lake, settings):
    sample_run(lake, settings)
    before = sorted(lake.store.objects)
    summary, _ = sample_run(lake, settings)

    assert sorted(lake.store.objects) == before
    assert all(" UNCHANGED " in line for line in summary.results[0].lines)
    # Stadiums are asked once per club: the second run has nothing to look up.
    assert summary.results[1].summary == "0 stadium(s) looked up"


def test_the_planning_reads_need_nothing_but_the_lake(lake, settings):
    sample_run(lake, settings)

    calendar = lake_reads.match_calendar(lake, SAMPLES_DAY)
    clubs = lake_reads.team_catalog(lake, SAMPLES_DAY)
    venues = lake_reads.venue_coordinates(lake, SAMPLES_DAY)

    assert len(calendar) == 144
    assert sum(m.is_finished for m in calendar) == 18
    assert len(clubs) == 36 and all(c.crest_url for c in clubs)
    assert lake_reads.stored_venue_team_ids(lake) == {c.team_id for c in clubs}
    assert sum(v.review_status == "RESOLVED" for v in venues.values()) == 34
    # Replayed odds are fictional: they never count as a real fetch.
    assert lake_reads.odds_state(lake) == (None, None)


def test_nothing_is_planned_for_a_day_before_the_lake_holds_anything(lake, settings):
    sample_run(lake, settings)
    assert lake_reads.match_calendar(lake, SAMPLES_DAY - timedelta(days=1)) == []


def match(match_id, kickoff, home, finished=False):
    return CalendarMatch(match_id, kickoff, kickoff.date(), home, 999, finished)


def test_forecasts_are_planned_per_venue_inside_the_horizon_only():
    day = date(2026, 10, 1)
    at = datetime(2026, 10, 3, 19, tzinfo=timezone.utc)
    matches = [
        match(1, at, home=10),
        match(2, at + timedelta(days=10), home=10),  # same venue: one request, wider range
        match(3, at + timedelta(days=20), home=20),  # beyond today + 15
        match(4, at, home=30, finished=True),  # played: no forecast needed
        match(5, at, home=40),  # stadium not resolved
    ]
    venues = {
        10: VenueCoordinates(10, 48.1, 11.5, "RESOLVED"),
        20: VenueCoordinates(20, 52.5, 13.4, "RESOLVED"),
        30: VenueCoordinates(30, 51.5, 0.1, "RESOLVED"),
        40: VenueCoordinates(40, None, None, "NOT_AVAILABLE"),
    }
    plan = plan_forecasts(matches, venues, day)
    assert [(r.venue_team_id, r.start_date, r.end_date) for r in plan] == [
        (10, date(2026, 10, 3), date(2026, 10, 13))
    ]


def test_weather_is_never_fetched_for_a_past_logical_date(lake, settings):
    context = CloudContext(lake=lake, logical_date=date(2020, 1, 1), settings=settings)
    assert "skipped" in ingest_weather(context, "run").summary
    assert lake.list_answers("open_meteo") == []


def test_a_contract_violation_leaves_no_object_of_the_day(lake, settings, monkeypatch):
    from deng.sources import contracts

    def broken(template, payload, label):
        if template.endswith("/matches"):
            raise contracts.ContractError(
                "football-data.org", label, ["score.fullTime.home missing"]
            )

    monkeypatch.setattr(contracts, "check_football", broken)
    with pytest.raises(ApiError):
        sample_run(lake, settings)
    assert lake.list_answers("football_data") == []


def test_odds_without_a_key_spend_no_credit_and_write_nothing(lake, settings):
    context = CloudContext(lake=lake, logical_date=SAMPLES_DAY, settings=settings)
    result = ingest_odds(context, "run", now=datetime(2026, 9, 23, 6, tzinfo=timezone.utc))
    assert "ODDS_API_KEY is not set" in result.summary
    assert lake.list_answers("odds_api") == []


class FakeOddsSession:
    """Answers The Odds API's request once and counts the calls."""

    def __init__(self):
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        assert "apiKey" in params  # sent to the API ...

        class Response:
            status_code = 200
            headers = {"x-requests-remaining": "450", "x-requests-used": "50"}
            url = "https://api.the-odds-api.com/v4/sports/x/odds?apiKey=secret"

            @staticmethod
            def json():
                return [{"id": "e1", "bookmakers": []}]

        return Response()


def test_odds_are_fetched_once_a_day_and_the_key_never_reaches_the_lake(
    lake, clean_env, monkeypatch
):
    monkeypatch.setenv("ODDS_API_KEY", "secret")
    monkeypatch.setenv("ODDS_API_SPORTS", "soccer_epl")
    settings = Settings(_env_file=None)
    session = FakeOddsSession()
    context = CloudContext(lake=lake, logical_date=SAMPLES_DAY, settings=settings, session=session)
    now = datetime(2026, 9, 23, 6, tzinfo=timezone.utc)

    first = ingest_odds(context, "run", now=now)
    second = ingest_odds(context, "run", now=now + timedelta(hours=1))

    assert session.calls == 1
    assert "first fetch" in first.summary and "skipped" in second.summary
    (obj,) = lake.list_answers("odds_api")
    envelope = lake.read_answer(obj)
    assert "secret" not in str(envelope)  # ... but never stored
    assert envelope["requests_remaining"] == 450
    assert lake_reads.odds_state(lake)[1] == 450
