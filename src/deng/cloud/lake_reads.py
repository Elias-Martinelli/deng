"""The questions the cloud ingestion may ask - all answered by the lake.

The local counterpart is deng.ingestion.raw_reads: before the weather source
can ask its API it must know which matches are coming up and where, the crest
source which crests are missing, the odds source when it last spent a credit.
Locally the raw zone in PostgreSQL answers that (sql/schema/009, 010). In the
cloud the raw zone is the bucket, so the same questions are answered from the
newest stored answers in it - never from BigQuery's staging or curated tables
(the layering rule of tests/test_layering.py holds for both targets).

Most answers come from object names alone (one list request). An object is
downloaded only when its content is needed: the newest fixture list, the
newest teams answers, the stadium answers of the clubs that host a match.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

from deng.cloud.lake import Lake, LakeObject, fetch_time, football_endpoint
from deng.ingestion.raw_reads import Club

COMPETITION = re.compile(r"competitions/(?P<code>[^/]+)")
SEASON_ENDPOINT = re.compile(r"competitions/(?P<code>[^/]+)/(matches|teams)")
SINGLE_TEAM = re.compile(r"teams/\d+")


@dataclass(frozen=True)
class CalendarMatch:
    """One fixture, as the planning needs to see it (cf. raw.match_calendar)."""

    match_id: int
    utc_kickoff: datetime
    match_date: date
    home_team_id: int
    away_team_id: int
    is_finished: bool


@dataclass(frozen=True)
class VenueCoordinates:
    """A club's stadium as OpenStreetMap answered (cf. raw.venue_coordinates)."""

    team_id: int
    latitude: float | None
    longitude: float | None
    review_status: str


def _kickoff(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def match_calendar(lake: Lake, until: date) -> list[CalendarMatch]:
    """Every fixture of the current seasons, from the newest fixture lists.

    Past-season answers (`~season=2023`) are skipped: their matches are all
    played, and nothing that is planned from this list concerns them.
    """
    newest: dict[int, tuple[tuple[date, str], CalendarMatch]] = {}
    for key, obj in lake.newest_per_key("football_data", until).items():
        endpoint, params = football_endpoint(key)
        if not endpoint.endswith("/matches") or params:
            continue
        envelope = lake.read_answer(obj)
        rank = (obj.ingestion_date, envelope.get("ingested_at") or "")
        for match in envelope["payload"].get("matches") or []:
            home = (match.get("homeTeam") or {}).get("id")
            away = (match.get("awayTeam") or {}).get("id")
            if match.get("id") is None or home is None or away is None or not match.get("utcDate"):
                continue
            kickoff = _kickoff(match["utcDate"])
            entry = CalendarMatch(
                match_id=int(match["id"]),
                utc_kickoff=kickoff,
                match_date=kickoff.date(),
                home_team_id=int(home),
                away_team_id=int(away),
                is_finished=match.get("status") == "FINISHED",
            )
            kept = newest.get(entry.match_id)
            if kept is None or rank > kept[0]:
                newest[entry.match_id] = (rank, entry)
    return sorted((entry for _, entry in newest.values()), key=lambda m: m.utc_kickoff)


def team_catalog(lake: Lake, until: date) -> list[Club]:
    """Every club, from the newest teams answers; the current season's spelling wins."""
    best: dict[int, tuple[tuple[bool, date, str], Club]] = {}
    for key, obj in lake.newest_per_key("football_data", until).items():
        endpoint, params = football_endpoint(key)
        if endpoint.endswith("/teams"):
            envelope = lake.read_answer(obj)
            teams = envelope["payload"].get("teams") or []
        elif SINGLE_TEAM.fullmatch(endpoint):
            envelope = lake.read_answer(obj)
            teams = [envelope["payload"]]
        else:
            continue
        rank = ("season" not in params, obj.ingestion_date, envelope.get("ingested_at") or "")
        for team in teams:
            if team.get("id") is None:
                continue
            club = Club(
                team_id=int(team["id"]),
                name=team.get("name") or "",
                venue=team.get("venue"),
                country=(team.get("area") or {}).get("name"),
                crest_url=team.get("crest"),
            )
            kept = best.get(club.team_id)
            if kept is None or rank > kept[0]:
                best[club.team_id] = (rank, club)
    return [club for _, (_, club) in sorted(best.items())]


def stored_venue_team_ids(lake: Lake) -> set[int]:
    """Clubs whose stadium has been looked up already (any day) - names only."""
    return {
        int(obj.key.removeprefix("team-"))
        for obj in lake.list_answers("osm_venues")
        if obj.key.startswith("team-") and obj.key.removeprefix("team-").isdigit()
    }


def venue_coordinates(
    lake: Lake, until: date, team_ids: Iterable[int] | None = None
) -> dict[int, VenueCoordinates]:
    """The newest stadium answer per club - only the requested clubs are downloaded."""
    wanted = None if team_ids is None else {f"team-{team_id}" for team_id in team_ids}
    venues: dict[int, VenueCoordinates] = {}
    for key, obj in lake.newest_per_key("osm_venues", until).items():
        if wanted is not None and key not in wanted:
            continue
        envelope = lake.read_answer(obj)
        payload = envelope.get("payload") or {}
        lat, lon = payload.get("lat"), payload.get("lon")
        venues[int(envelope["team_id"])] = VenueCoordinates(
            team_id=int(envelope["team_id"]),
            latitude=round(float(lat), 5) if lat is not None else None,
            longitude=round(float(lon), 5) if lon is not None else None,
            review_status=envelope["review_status"],
        )
    return venues


def stored_crest_keys(lake: Lake) -> set[str]:
    """URL hashes of every crest stored already - the incremental load, from names only."""
    return {obj.key for obj in lake.list_answers("team_crests")}


def odds_state(
    lake: Lake, request_key: str | None = None, source: str = "the-odds-api.com"
) -> tuple[datetime | None, int | None]:
    """When the API was last asked (for one request, or at all) and the credits it reported.

    Replayed samples are ignored, like in the local raw zone: their fetch times
    are September's and their quota is fictional.
    """
    candidates: list[LakeObject] = [
        obj
        for obj in lake.list_answers("odds_api")
        if request_key is None or obj.key.startswith(request_key + "~")
    ]
    for obj in sorted(candidates, key=lambda o: fetch_time(o.key), reverse=True):
        envelope = lake.read_answer(obj)
        if envelope.get("source") == source:
            return fetch_time(obj.key), envelope.get("requests_remaining")
    return None, None


def cached_seasons(lake: Lake, until: date) -> set[tuple[str, str]]:
    """Past seasons already in the lake, which a run therefore does not ask again.

    The rule of the local raw zone (deng.sources.football_data): a season answer
    is reused once the competition's *current* season starts in a later year -
    so the season still being played is always asked again.
    """
    newest = lake.newest_per_key("football_data", until)
    current_start: dict[str, int] = {}
    for key, obj in newest.items():
        endpoint, params = football_endpoint(key)
        found = COMPETITION.fullmatch(endpoint)
        if found is None or params:
            continue
        start = (lake.read_answer(obj)["payload"].get("currentSeason") or {}).get("startDate")
        if start:
            current_start[found["code"]] = int(start[:4])
    cached: set[tuple[str, str]] = set()
    for key in newest:
        endpoint, params = football_endpoint(key)
        found = SEASON_ENDPOINT.fullmatch(endpoint)
        season = params.get("season")
        if found and season and current_start.get(found["code"], 0) > int(season):
            cached.add((endpoint, season))
    return cached
