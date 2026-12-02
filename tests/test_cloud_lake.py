"""The data lake's layout and write semantics (deng.cloud.lake) - no cloud needed.

Claims defended: an object name is deterministic per question and day (a rerun
overwrites instead of adding), names can be parsed back without reading the
object, the envelope of every table has exactly the columns of its BigQuery
raw table, and a write reports whether the source changed.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from deng.cloud.lake import (
    ENVELOPE_FIELDS,
    RAW_TABLES,
    Lake,
    MemoryObjectStore,
    crest_envelope,
    fetch_time,
    football_endpoint,
    football_envelope,
    football_key,
    forecast_envelope,
    object_name,
    odds_envelope,
    odds_fetch_key,
    odds_request_key,
    parse_object_name,
    venue_envelope,
)

DDL = Path(__file__).resolve().parents[1] / "sql" / "bigquery" / "schema" / "010_raw_tables.sql"
DAY = date(2026, 9, 23)
NOW = datetime(2026, 9, 23, 4, 0, tzinfo=timezone.utc)


def ddl_columns() -> dict[str, list[str]]:
    """Column names per raw table, read from the CREATE TABLE statements."""
    tables = {}
    for name, body in re.findall(
        r"CREATE TABLE IF NOT EXISTS \{\{ raw \}\}\.(\w+) \((.*?)\n\)", DDL.read_text(), re.S
    ):
        tables[name] = [line.split()[0] for line in body.strip().splitlines() if line.strip()]
    return tables


def test_every_envelope_has_exactly_the_columns_of_its_raw_table():
    columns = ddl_columns()
    assert sorted(columns) == sorted(RAW_TABLES)
    for table in RAW_TABLES:
        assert list(ENVELOPE_FIELDS[table]) == columns[table], table


def test_object_names_are_deterministic_and_parse_back():
    key = football_key("competitions/CL/matches", {"season": "2023"})
    name = object_name("football_data", DAY, key)
    assert (
        name
        == "raw/football_data/ingestion_date=2026-09-23/competitions.CL.matches~season=2023.json"
    )
    assert object_name("football_data", DAY, key) == name
    parsed = parse_object_name(name)
    assert (parsed.table, parsed.ingestion_date, parsed.key) == ("football_data", DAY, key)
    assert football_endpoint(parsed.key) == ("competitions/CL/matches", {"season": "2023"})
    assert football_endpoint(football_key("teams/86", {})) == ("teams/86", {})


@pytest.mark.parametrize("key", ["../escape", "a/b", "spaces here", "", "x" * 300])
def test_a_key_that_could_change_the_path_is_refused(key):
    with pytest.raises(ValueError):
        object_name("football_data", DAY, key)


def test_an_endpoint_or_parameter_that_cannot_be_a_name_is_refused():
    with pytest.raises(ValueError):
        football_key("competitions/../x", {})
    with pytest.raises(ValueError):
        football_key("competitions/CL/matches", {"season": "2023/24"})


def test_names_outside_the_layout_are_ignored():
    assert parse_object_name("raw/team_crest_images/abc") is None
    assert parse_object_name("raw/football_data/2026-09-23/x.json") is None


def football(payload: dict, run_id: str = "run-1") -> dict:
    return football_envelope(
        source="football-data.org",
        endpoint="competitions/CL/matches",
        request_params={},
        request_url="https://api.football-data.org/v4/competitions/CL/matches",
        ingestion_date=DAY,
        ingested_at=NOW,
        run_id=run_id,
        payload=payload,
    )


def test_a_rerun_overwrites_the_days_object_and_says_whether_the_source_changed():
    store = MemoryObjectStore()
    lake = Lake(store, "bucket")
    first = lake.put_answer("football_data", DAY, "competitions.CL.matches", football({"a": 1}))
    again = lake.put_answer("football_data", DAY, "competitions.CL.matches", football({"a": 1}))
    changed = lake.put_answer(
        "football_data", DAY, "competitions.CL.matches", football({"a": 2}, "run-2")
    )
    assert (first.action, again.action, changed.action) == ("INSERTED", "UNCHANGED", "UPDATED")
    assert first.name == again.name == changed.name
    assert len(store.objects) == 1
    assert lake.read_answer(first.name)["run_id"] == "run-2"


def test_an_answer_is_one_line_of_json_a_bigquery_load_can_read():
    store = MemoryObjectStore()
    lake = Lake(store, "bucket")
    put = lake.put_answer(
        "football_data", DAY, "competitions.CL.matches", football({"name": "Bodø/Glimt"})
    )
    data, content_type, metadata = store.objects[put.name]
    assert content_type == "application/x-ndjson"
    assert data.count(b"\n") == 1 and data.endswith(b"\n")
    envelope = json.loads(data)
    assert envelope["payload"]["name"] == "Bodø/Glimt"
    assert envelope["ingested_at"] == "2026-09-23T04:00:00.000000Z"
    assert metadata["payload_hash"] == envelope["payload_hash"]
    assert lake.uri(put.name) == f"gs://bucket/{put.name}"


def test_an_envelope_with_the_wrong_fields_is_refused():
    lake = Lake(MemoryObjectStore(), "bucket")
    envelope = football({"a": 1})
    envelope["unexpected"] = True
    with pytest.raises(ValueError, match="differ"):
        lake.put_answer("football_data", DAY, "x", envelope)


def test_newest_per_key_never_looks_past_the_given_day():
    lake = Lake(MemoryObjectStore(), "bucket")
    for day in (DAY - timedelta(days=1), DAY, DAY + timedelta(days=1)):
        lake.put_answer("football_data", day, "competitions.CL.matches", football({"d": str(day)}))
    newest = lake.newest_per_key("football_data", DAY)
    assert newest["competitions.CL.matches"].ingestion_date == DAY
    assert lake.ingestion_dates("football_data") == [
        DAY - timedelta(days=1),
        DAY,
        DAY + timedelta(days=1),
    ]


def test_every_envelope_builder_matches_its_table():
    builders = {
        "football_data": football({"matches": []}),
        "open_meteo": forecast_envelope(
            source="open-meteo.com",
            endpoint="v1/forecast",
            venue_team_id=5,
            request_params={"latitude": 48.2},
            request_url="u",
            ingestion_date=DAY,
            ingested_at=NOW,
            run_id="r",
            payload={"hourly": {}},
        ),
        "osm_venues": venue_envelope(
            source="openstreetmap.org",
            endpoint="search",
            team_id=5,
            request_params={"q": "x"},
            request_url="u",
            ingestion_date=DAY,
            ingested_at=NOW,
            run_id="r",
            review_status="NOT_AVAILABLE",
            review_note="no hit",
            timezone_name=None,
            payload=None,
        ),
        "odds_api": odds_envelope(
            source="the-odds-api.com",
            endpoint="sports/soccer_uefa_champs_league/odds",
            request_params={"regions": "eu"},
            request_url="u",
            ingestion_date=DAY,
            fetched_at=NOW,
            run_id="r",
            payload=[],
            requests_remaining=400,
            requests_used=100,
            requests_last=1,
        ),
        "team_crests": crest_envelope(
            crest_url="https://crests/5.png",
            team_id=5,
            content_type="image/png",
            body=b"png",
            image_object="raw/team_crest_images/abc",
            ingestion_date=DAY,
            fetched_at=NOW,
            run_id="r",
        ),
    }
    for table, envelope in builders.items():
        assert tuple(envelope) == ENVELOPE_FIELDS[table], table


def test_odds_keys_carry_the_request_and_the_second_of_the_fetch():
    request = odds_request_key("sports/soccer_epl/odds", {"regions": "eu", "markets": "h2h"})
    assert request.startswith("soccer_epl~")
    assert request == odds_request_key(
        "sports/soccer_epl/odds", {"markets": "h2h", "regions": "eu"}
    )
    key = odds_fetch_key(request, datetime(2026, 9, 21, 14, 5, 9, tzinfo=timezone.utc))
    assert fetch_time(key) == datetime(2026, 9, 21, 14, 5, 9, tzinfo=timezone.utc)


def test_the_cloud_extra_is_detected_without_importing_it(monkeypatch):
    """An install without the extra must answer False, not crash.

    `find_spec("google.cloud.bigquery")` raises when `google.cloud` is missing;
    the Dagster definitions and this test suite both ask the question on import.
    """
    import sys

    from deng import cloud

    # An install without the extra: no google.cloud package. Modules another
    # test already imported are removed too - find_spec answers those from
    # sys.modules without looking at the parent.
    for name in ("google.cloud.storage", "google.cloud.bigquery"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setitem(sys.modules, "google.cloud", None)
    assert cloud.extra_installed() is False
