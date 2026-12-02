"""The cloud path end to end, against the GCS and BigQuery emulators.

Claims defended - the final milestone's, measured rather than asserted:
  * the sample day runs from the sources to curated BigQuery tables:
    ingest -> lake -> load -> transform -> checks -> verification;
  * a rerun of the same day adds and changes nothing - the same objects with
    the same answers (only their run id and write time are refreshed, as in
    the local loader), the same raw rows, the same history partitions;
  * the raw zone can be rebuilt from the bucket alone;
  * the cloud warehouse reproduces the local PostgreSQL product for the same
    day (one pipeline, two targets);
  * a hostile string survives the SQL rendering unchanged.

Skipped unless both emulators answer (`make cloud-emulators`) and the cloud
extra is installed. One full run takes about two minutes on the emulator, so
the module shares it between the tests instead of running it per test.
"""

import os
import uuid

import pytest

from deng.clock import SAMPLES_DATE, replaying
from deng.config import Settings

pytestmark = pytest.mark.cloud_emulator

STORAGE_EMULATOR = os.environ.get("STORAGE_EMULATOR_HOST") or "http://localhost:4443"
BIGQUERY_EMULATOR = os.environ.get("BIGQUERY_EMULATOR_HOST") or "http://localhost:9050"


@pytest.fixture(scope="module")
def cloud_settings():
    """An isolated bucket and dataset prefix per test module, on the emulators."""
    suffix = uuid.uuid4().hex[:8]
    with pytest.MonkeyPatch.context() as patch:
        for name, value in {
            "GCP_PROJECT_ID": "deng-local",
            "GCS_RAW_BUCKET": f"deng-test-{suffix}",
            "BIGQUERY_DATASET_PREFIX": f"test_{suffix}",
            "STORAGE_EMULATOR_HOST": STORAGE_EMULATOR,
            "BIGQUERY_EMULATOR_HOST": BIGQUERY_EMULATOR,
            "FOOTBALL_DATA_COMPETITIONS": "CL",
            "FOOTBALL_DATA_SEASONS": "",
        }.items():
            patch.setenv(name, value)
        yield Settings(_env_file=None)


@pytest.fixture(scope="module")
def env(cloud_settings):
    from deng.cloud.cli import command_init, connect_cloud

    environment = connect_cloud(cloud_settings)
    assert command_init(environment) == 0
    return environment


@pytest.fixture(scope="module")
def first_run(env):
    """The sample day, once, on its own clock - what `make cloud-run-samples` does."""
    from deng.cloud.cli import command_run

    with replaying(SAMPLES_DATE):
        return command_run(env, SAMPLES_DATE, from_samples=True)


def lake_answers(env) -> dict[str, dict | None]:
    """Every object in the lake, without the provenance each rewrite refreshes."""
    answers: dict[str, dict | None] = {}
    for name in env.lake.store.list("raw/"):
        if not name.endswith(".json"):  # a crest image; a sample run stores none
            answers[name] = None
            continue
        envelope = env.lake.read_answer(name)
        answers[name] = {k: v for k, v in envelope.items() if k not in ("run_id", "ingested_at")}
    return answers


def counts(env) -> dict[str, int]:
    tables = [f"raw.{t}" for t in ("football_data", "osm_venues", "open_meteo", "odds_api")]
    tables += [
        "staging.matches",
        "curated.fact_match",
        "curated.fact_team_match_form",
        "curated.fact_match_prediction",
        "curated.fact_bookmaker_odds",
        "curated.fact_match_snapshot",
        "curated.dim_date",
    ]
    return {table: env.warehouse.count(table) for table in tables}


def test_init_can_run_again(env):
    from deng.cloud.cli import command_init

    assert command_init(env) == 0


def test_the_sample_day_runs_from_the_sources_to_curated_bigquery_tables(env, first_run):
    assert first_run == 0
    found = counts(env)
    assert found["raw.football_data"] == 4
    assert found["raw.osm_venues"] == 36
    assert found["raw.odds_api"] == 2
    assert found["curated.fact_match"] == 144
    assert found["curated.fact_team_match_form"] == 288
    assert found["curated.fact_match_prediction"] == 144
    assert found["curated.fact_bookmaker_odds"] == 87
    # Every TIMED match of the 20 September answer kicks off after 23 Sep 06:00.
    assert found["curated.fact_match_snapshot"] == 126
    assert found["curated.dim_date"] == 730  # 2026 and 2027, whole years


def test_every_answer_is_in_the_lake_under_the_logical_date(env, first_run):
    names = env.lake.store.list("raw/")
    assert all("/ingestion_date=2026-09-23/" in n for n in names if n.endswith(".json"))
    assert len(env.lake.list_answers("football_data", SAMPLES_DATE)) == 4


def test_the_checks_ran_and_no_critical_one_failed(env, first_run):
    meta = env.warehouse.datasets.references()["meta"]
    rows = env.warehouse.query(
        f"SELECT severity, passed, COUNT(*) AS n FROM {meta}.dq_results "
        f"WHERE checked_at = (SELECT MAX(checked_at) FROM {meta}.dq_results) "
        "GROUP BY severity, passed"
    )
    summary = {(r["severity"], r["passed"]): r["n"] for r in rows}
    assert summary.get(("CRITICAL", False), 0) == 0
    # The two WARNINGs a sample run always has: the form window and the crests.
    assert summary.get(("WARNING", False), 0) == 2
    assert sum(summary.values()) == 29


def test_the_verification_queries_pass(env, first_run):
    from deng.cloud.cli import command_verify

    assert command_verify(env) == 0


def test_a_rerun_of_the_same_day_changes_nothing(env, first_run):
    from deng.cloud.cli import command_run

    before, answers = counts(env), lake_answers(env)
    with replaying(SAMPLES_DATE):
        assert command_run(env, SAMPLES_DATE, from_samples=True) == 0
    assert counts(env) == before
    assert lake_answers(env) == answers


def test_the_raw_zone_can_be_rebuilt_from_the_bucket_alone(env, first_run):
    before = counts(env)
    loaded = env.warehouse.load_raw(env.lake, dates=None)
    assert loaded["football_data"] == before["raw.football_data"]
    assert counts(env) == before


def test_the_dagster_cloud_job_runs_the_same_pipeline(env, first_run, monkeypatch):
    """The orchestrated path: one partition of cloud_daily_pipeline, as the schedule runs it."""
    dg = pytest.importorskip("dagster", reason="orchestrator extra not installed")
    from deng.orchestration.definitions import defs

    monkeypatch.setenv("INGEST_SOURCE", "samples")
    before = counts(env)
    job = defs.resolve_job_def("cloud_daily_pipeline")
    with dg.instance_for_test() as instance:
        result = job.execute_in_process(
            partition_key=SAMPLES_DATE.isoformat(), instance=instance, raise_on_error=False
        )
    assert result.success
    materialized = {"/".join(e.asset_key.path) for e in result.get_asset_materialization_events()}
    assert materialized == {"cloud/lake", "cloud/raw", "cloud/curated", "cloud/dq_results"}
    # The same day again, through the scheduler's code path: nothing duplicates.
    assert counts(env) == before


@pytest.mark.parametrize(
    "hostile",
    ['x"; DROP TABLE t; --', "it's \\ a \\\" mix\nwith\tcontrols", "Fenerbahçe ⚽ Bodø/Glimt"],
)
def test_a_hostile_string_survives_the_sql_rendering(env, hostile):
    from deng.cloud.sql import literal

    assert env.warehouse.query(f"SELECT {literal(hostile)} AS v")[0]["v"] == hostile


@pytest.mark.postgres
def test_the_cloud_warehouse_reproduces_the_local_product(env, first_run, connection, capsys):
    """One pipeline, two targets: the same day gives the same curated numbers."""
    from deng import pipeline

    with replaying(SAMPLES_DATE):
        assert pipeline.command_run(SAMPLES_DATE, from_samples=True) == 0
    capsys.readouterr()
    curated = env.warehouse.datasets.references()["curated"]

    def both(columns: str, table: str, where: str = "") -> tuple[set, set]:
        local = {
            tuple(r) for r in connection.execute(f"SELECT {columns} FROM curated.{table} {where}")
        }
        cloud = {
            tuple(r.values())
            for r in env.warehouse.query(f"SELECT {columns} FROM {curated}.{table} {where}")
        }
        return local, cloud

    for columns, table, where in (
        ("match_id, home_team_id, away_team_id, status, is_upcoming, outcome", "fact_match", ""),
        (
            "match_id, team_id, matches_considered, points_last_5, goals_scored_last_5, "
            "goals_conceded_last_5, days_since_last_match",
            "fact_team_match_form",
            "",
        ),
        ("match_id, weather_status", "fact_match_weather", ""),
        ("team_id, coordinates_status, osm_reference", "dim_venue", ""),
        (
            "match_id, home_prob, draw_prob, away_prob",
            "fact_match_prediction",
            "WHERE as_of_date = '2026-09-23'",
        ),
        (
            "match_id, bookmaker_key, home_price, draw_price, away_price, home_prob_fair",
            "fact_bookmaker_odds",
            "",
        ),
    ):
        local, cloud = both(columns, table, where)
        assert local == cloud, f"{table}: {sorted(local ^ cloud)[:3]}"
