"""The BigQuery warehouse: load the lake into raw, transform, count.

Three operations, each idempotent:

* **load** - copy one ingestion date (or all of them) from the bucket into the
  raw tables. The day's objects are loaded into `<table>__landing` (a load job,
  free in BigQuery), then one transaction deletes that day's partition and
  inserts the landing rows. Loading a day twice leaves it as it was.
* **transform** - run the SQL files of sql/bigquery/transform/ in chains, each
  chain one multi-statement transaction: football, weather, odds (with the
  Python event matcher in between, as locally), snapshot. Every file replaces
  the slice of its table it owns - the whole table for current state, one date
  partition for history - so a rerun replaces, never appends.
* **init** - apply sql/bigquery/schema/ (CREATE ... IF NOT EXISTS, CREATE OR
  REPLACE VIEW). Terraform creates the datasets; against the emulators, init
  creates them (and the bucket) itself, because there is no Terraform there.

Nothing here reads a local file except the SQL and the alias CSV.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from deng.clock import pipeline_now, pipeline_today, scheduled_moment
from deng.cloud.lake import RAW_PREFIX, RAW_TABLES, Lake
from deng.cloud.sql import dataset_reference, literal, read_sql, render, sql_files
from deng.config import Settings
from deng.transformation import odds_matching

logger = logging.getLogger(__name__)

ZONES = ("raw", "staging", "curated", "meta")

FOOTBALL_CHAIN: tuple[str, ...] = (
    "transform/110_staging_matches.sql",
    "transform/111_staging_teams.sql",
    "transform/112_staging_standings.sql",
    "transform/210_dim_team.sql",
    "transform/215_dim_date.sql",
    "transform/220_fact_match.sql",
    "transform/230_fact_team_match_form.sql",
    "transform/240_fact_match_prediction.sql",
)
WEATHER_CHAIN: tuple[str, ...] = (
    "transform/305_staging_venues.sql",
    "transform/310_staging_weather_forecast.sql",
    "transform/320_dim_venue.sql",
    "transform/330_fact_match_weather.sql",
)
ODDS_STAGING_CHAIN: tuple[str, ...] = ("transform/410_staging_bookmaker_odds.sql",)
ODDS_CURATED_CHAIN: tuple[str, ...] = ("transform/420_fact_bookmaker_odds.sql",)
SNAPSHOT_CHAIN: tuple[str, ...] = ("transform/510_fact_match_snapshot.sql",)

# Reported after a transformation: the size of every table it wrote.
COUNTED_TABLES: tuple[str, ...] = (
    "staging.matches",
    "staging.teams",
    "staging.standings",
    "staging.venues",
    "staging.weather_forecast",
    "staging.bookmaker_odds",
    "staging.odds_event_match",
    "curated.dim_team",
    "curated.dim_venue",
    "curated.dim_date",
    "curated.fact_match",
    "curated.fact_team_match_form",
    "curated.fact_match_weather",
    "curated.fact_match_prediction",
    "curated.fact_bookmaker_odds",
    "curated.fact_match_snapshot",
)

# A load job accepts up to 10 000 URIs; a few hundred days per job is plenty.
URIS_PER_LOAD_JOB = 500
EVENT_ROWS_PER_INSERT = 500


@dataclass(frozen=True)
class Datasets:
    """The four datasets of the warehouse, named <prefix>_<zone>."""

    project: str
    prefix: str

    def name(self, zone: str) -> str:
        """Dataset name of one zone."""
        return f"{self.prefix}_{zone}"

    def table_id(self, zone: str, table: str) -> str:
        """project.dataset.table, the form the client library takes."""
        return f"{self.project}.{self.name(zone)}.{table}"

    def references(self) -> dict[str, str]:
        """{{ raw }} -> `project`.prefix_raw, and so on: the SQL placeholders."""
        return {zone: dataset_reference(self.project, self.name(zone)) for zone in ZONES}


@dataclass
class TransformResult:
    """What one cloud transformation did."""

    logical_date: date
    row_counts: dict[str, int] = field(default_factory=dict)
    events_matched: int = 0
    events_unmatched: list[str] = field(default_factory=list)


class Warehouse:
    """One BigQuery project, four datasets, and the SQL that fills them."""

    def __init__(self, client: Any, settings: Settings) -> None:
        """Bind a BigQuery client to the configured datasets."""
        self.client = client
        self.settings = settings
        self.datasets = Datasets(
            project=settings.gcp_project_id or client.project,
            prefix=settings.bigquery_dataset_prefix,
        )
        self.emulator = bool(settings.bigquery_emulator_host)

    # --- executing SQL ------------------------------------------------------

    def query(self, sql: str, timeout: float = 1800) -> list[dict[str, Any]]:
        """Run one statement or script; the rows of its last statement.

        On BigQuery the client's default job retry resubmits a job that failed
        for a transient reason (rate limit, backend error). The emulator's
        errors are never transient, so there the first error is final.
        """
        from google.cloud.bigquery.retry import DEFAULT_JOB_RETRY, DEFAULT_RETRY

        if self.emulator:
            job = self.client.query(sql, retry=None, job_retry=None)
            rows = job.result(retry=None, timeout=timeout)
        else:
            job = self.client.query(sql, retry=DEFAULT_RETRY, job_retry=DEFAULT_JOB_RETRY)
            rows = job.result(timeout=timeout)
        return [dict(row.items()) for row in rows]

    def values(self, **literals: Any) -> dict[str, str]:
        """Placeholder values: the dataset references plus typed literals."""
        rendered = self.datasets.references()
        rendered.update({name: literal(value) for name, value in literals.items()})
        return rendered

    def clock(self, logical_date: date, sample_replay: bool = False) -> dict[str, str]:
        """The time placeholders of a transformation for one logical date.

        logical_date / snapshot_at  what the history partitions are stamped with;
        today / now                 what current state is judged by: the pipeline
                                    clock (the replayed moment of a sample run).
        """
        return self.values(
            logical_date=logical_date,
            snapshot_at=scheduled_moment(logical_date),
            today=pipeline_today(),
            now=pipeline_now(),
            sample_replay=sample_replay,
        )

    def run_file(self, relative: str, values: dict[str, str]) -> list[dict[str, Any]]:
        """Render and run one SQL file."""
        return self.query(render(read_sql(relative), values))

    def run_chain(self, files: Sequence[str], values: dict[str, str]) -> None:
        """Run several SQL files as ONE transaction: all of them land, or none.

        BigQuery rolls an open transaction back when a statement of the script
        fails, so the previous data product stays in place.
        """
        body = "\n\n".join(render(read_sql(relative), values) for relative in files)
        logger.info("transaction: %s", ", ".join(f.rsplit("/", 1)[-1] for f in files))
        self.query(f"BEGIN TRANSACTION;\n\n{body}\n\nCOMMIT TRANSACTION;")

    def count(self, table: str) -> int:
        """Rows of one table, named as zone.table (e.g. curated.fact_match)."""
        zone, name = table.split(".", 1)
        rows = self.query(
            f"SELECT COUNT(*) AS n FROM {self.datasets.references()[zone]}.{name}"  # noqa: S608
        )
        return int(rows[0]["n"]) if rows else 0

    # --- init -----------------------------------------------------------------

    def ensure_datasets(self) -> None:
        """Check that Terraform created the datasets; create them on the emulator only.

        Raises:
            RuntimeError: when a dataset is missing in Google Cloud - the
                pipeline's role cannot (and should not) create datasets.
        """
        from google.api_core.exceptions import NotFound
        from google.cloud import bigquery

        for zone in ZONES:
            dataset_id = f"{self.datasets.project}.{self.datasets.name(zone)}"
            try:
                self.client.get_dataset(dataset_id)
                continue
            except NotFound as exc:
                if not self.emulator:
                    raise RuntimeError(
                        f"dataset {dataset_id} does not exist - run `make tf-apply` first, and "
                        "check that BIGQUERY_DATASET_PREFIX matches terraform's dataset_prefix"
                    ) from exc
            # Emulator only. Asked after the lookup, not with exists_ok: the
            # emulator answers "already exists" with a 500, which the client
            # would retry for minutes.
            self.client.create_dataset(bigquery.Dataset(dataset_id), retry=None)

    def apply_schema(self) -> list[str]:
        """Create every table and view (idempotent). Returns the files applied."""
        self.ensure_datasets()
        applied = []
        for relative in sql_files("schema"):
            logger.info("applying %s", relative)
            self.run_file(relative, self.values())
            applied.append(relative.rsplit("/", 1)[-1])
        return applied

    # --- load -----------------------------------------------------------------

    def load_raw(
        self,
        lake: Lake,
        dates: Iterable[date] | None = None,
        tables: Sequence[str] = RAW_TABLES,
    ) -> dict[str, int]:
        """Copy answers from the lake into the raw tables, one day = one partition.

        Args:
            lake: Where the answers are.
            dates: The ingestion dates to (re)load; None reloads every day the
                lake holds - the warehouse rebuilt from the bucket.
            tables: The raw tables to load.

        Returns:
            Rows loaded per table (0 when the lake holds nothing for the days).
        """
        from google.cloud import bigquery

        wanted = None if dates is None else set(dates)
        loaded: dict[str, int] = {}
        for table in tables:
            days = [d for d in lake.ingestion_dates(table) if wanted is None or d in wanted]
            if not days:
                loaded[table] = 0
                continue
            target = self.client.get_table(self.datasets.table_id("raw", table))
            landing = self.datasets.table_id("raw", f"{table}__landing")
            uris = [
                lake.uri(f"{RAW_PREFIX}/{table}/ingestion_date={day.isoformat()}/*.json")
                for day in days
            ]
            for start in range(0, len(uris), URIS_PER_LOAD_JOB):
                config = bigquery.LoadJobConfig(
                    source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                    schema=target.schema,
                    # Strict: an envelope field the table does not know is a
                    # writer bug, not something to drop silently.
                    ignore_unknown_values=False,
                    write_disposition=(
                        bigquery.WriteDisposition.WRITE_TRUNCATE
                        if start == 0
                        else bigquery.WriteDisposition.WRITE_APPEND
                    ),
                )
                job = self.client.load_table_from_uri(
                    uris[start : start + URIS_PER_LOAD_JOB], landing, job_config=config
                )
                job.result(timeout=1800)
            columns = ", ".join(field.name for field in target.schema)
            raw = self.datasets.references()["raw"]
            self.query(
                "BEGIN TRANSACTION;\n"
                f"DELETE FROM {raw}.{table} WHERE ingestion_date IN "
                f"(SELECT DISTINCT ingestion_date FROM {raw}.{table}__landing);\n"
                f"INSERT INTO {raw}.{table} ({columns}) "
                f"SELECT {columns} FROM {raw}.{table}__landing;\n"
                "COMMIT TRANSACTION;"
            )
            loaded[table] = self.count(f"raw.{table}__landing")
            logger.info("raw.%s: %s row(s) from %s day(s)", table, loaded[table], len(days))
        return loaded

    # --- transform --------------------------------------------------------------

    def transform(self, logical_date: date, sample_replay: bool = False) -> TransformResult:
        """Raw -> staging -> curated for one logical date, chain by chain."""
        values = self.clock(logical_date, sample_replay)
        result = TransformResult(logical_date=logical_date)
        self.run_chain(FOOTBALL_CHAIN, values)
        self.run_chain(WEATHER_CHAIN, values)
        self.run_chain(ODDS_STAGING_CHAIN, values)
        result.events_matched, result.events_unmatched = self.match_events()
        self.run_chain(ODDS_CURATED_CHAIN, values)
        self.run_chain(SNAPSHOT_CHAIN, values)
        for table in COUNTED_TABLES:
            result.row_counts[table] = self.count(table)
        return result

    def match_events(self) -> tuple[int, list[str]]:
        """Resolve every staged bookmaker event to a fixture (Python, as locally).

        The rules are deng.transformation.odds_matching's - kick-off within 3 h,
        both club names similar, the alias file for the hard cases, ambiguity
        stays UNMATCHED. Only the reading and writing is BigQuery's. Every
        event is resolved again on every run, so a new alias takes effect
        without a manual repair.
        """
        refs = self.datasets.references()
        aliases = odds_matching.load_aliases()
        fixtures = [
            odds_matching.Fixture(
                int(row["match_id"]),
                row["utc_kickoff"],
                _spellings(
                    row["home_team_id"], aliases, row["h_name"], row["h_short"], row["h_tla"]
                ),
                _spellings(
                    row["away_team_id"], aliases, row["a_name"], row["a_short"], row["a_tla"]
                ),
            )
            for row in self.query(
                "SELECT m.match_id, m.utc_kickoff, m.home_team_id, m.away_team_id, "
                "h.name AS h_name, h.short_name AS h_short, h.tla AS h_tla, "
                "a.name AS a_name, a.short_name AS a_short, a.tla AS a_tla "
                f"FROM {refs['curated']}.fact_match AS m "
                f"JOIN {refs['curated']}.dim_team AS h ON h.team_id = m.home_team_id "
                f"JOIN {refs['curated']}.dim_team AS a ON a.team_id = m.away_team_id"
            )
        ]
        events = self.query(
            "SELECT event_id, ANY_VALUE(commence_time) AS commence_time, "
            "ANY_VALUE(home_team_name) AS home, ANY_VALUE(away_team_name) AS away "
            f"FROM {refs['staging']}.bookmaker_odds GROUP BY event_id ORDER BY event_id"
        )
        matched, unmatched, rows = 0, [], []
        matched_at = pipeline_now()
        for event in events:
            found = odds_matching.resolve_event(
                event["home"], event["away"], event["commence_time"], fixtures
            )
            if found.match_id is None:
                unmatched.append(
                    f"{event['home']} vs {event['away']} ({event['commence_time']:%d %b %H:%M} UTC)"
                )
            else:
                matched += 1
            rows.append(
                (
                    event["event_id"],
                    found.match_id,
                    event["commence_time"],
                    event["home"],
                    event["away"],
                    "NAME" if found.match_id is not None else "UNMATCHED",
                    _decimal(found.confidence),
                    found.note,
                    matched_at,
                )
            )
        self._replace_event_matches(rows)
        for label in unmatched:
            logger.warning("odds event not resolved to a fixture: %s", label)
        return matched, unmatched

    def _replace_event_matches(self, rows: list[tuple[Any, ...]]) -> None:
        """Replace staging.odds_event_match in one transaction, from typed literals."""
        target = f"{self.datasets.references()['staging']}.odds_event_match"
        columns = (
            "event_id, match_id, commence_time, home_team_name, away_team_name, "
            "method, confidence, note, matched_at"
        )
        statements = [f"DELETE FROM {target} WHERE TRUE;"]
        for start in range(0, len(rows), EVENT_ROWS_PER_INSERT):
            chunk = rows[start : start + EVENT_ROWS_PER_INSERT]
            values = ",\n".join(
                "(" + ", ".join(literal(value) for value in row) + ")" for row in chunk
            )
            statements.append(f"INSERT INTO {target} ({columns}) VALUES\n{values};")
        self.query("BEGIN TRANSACTION;\n" + "\n".join(statements) + "\nCOMMIT TRANSACTION;")


def _spellings(
    team_id: int, aliases: dict[int, list[str]], *names: str | None
) -> tuple[frozenset[str], ...]:
    """Every spelling of one club, normalised - as odds_matching.load_fixtures builds them."""
    candidates = [name for name in names if name] + aliases.get(int(team_id), [])
    return tuple(odds_matching.normalise(name) for name in candidates)


def _decimal(value: float) -> Decimal:
    """A confidence (0..1, three decimals) as an exact NUMERIC literal value."""
    return Decimal(str(round(value, 3)))
