"""Command line of the cloud path: `python -m deng.cloud <command>`.

    init                                create the BigQuery tables and views (idempotent)
    ingest [--date D] [--only SOURCE]   ask the sources, write the answers to the lake
    load [--date D | --all]             lake -> raw tables (one day, or the whole lake)
    transform [--date D]                raw -> staging -> curated in BigQuery
    dq [--date D]                       the data-quality checks; exit 1 on a CRITICAL failure
    run [--date D]                      ingest, load, transform, dq - the daily sequence
    backfill --from D1 --to D2          ingest, load, transform per day, then dq once
    verify                              the verification queries of sql/bigquery/verify/

Every command takes `--from-samples`: replay the committed answers on the
samples' own clock (deng.clock.SAMPLES_DATE), so the cloud path runs without
an API key - and, with the emulators of `make cloud-emulators`, without a
Google account. The Dagster assets (deng.orchestration.cloud) call these
same functions.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import date, timedelta

from deng.clock import SAMPLES_DATE, pipeline_today, replaying
from deng.cloud.ingest import SOURCE_NAMES, CloudContext, ingest_all
from deng.cloud.lake import GcsObjectStore, Lake
from deng.cloud.quality import run_checks
from deng.cloud.run_log import BigQueryRunLog, recorded
from deng.cloud.sql import read_sql, render, sql_files
from deng.cloud.warehouse import Warehouse
from deng.config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class CloudEnvironment:
    """The bucket and the warehouse of one configuration."""

    settings: Settings
    lake: Lake
    warehouse: Warehouse

    @property
    def run_log(self) -> BigQueryRunLog:
        """Where every step records itself."""
        return BigQueryRunLog(self.warehouse)


def connect_cloud(settings: Settings | None = None) -> CloudEnvironment:
    """Clients for the configured project (or the emulators) - nothing is created here."""
    settings = settings or get_settings()
    settings.require_cloud()
    from deng.cloud.clients import bigquery_client, storage_client

    store = GcsObjectStore(storage_client(settings), settings.gcs_raw_bucket)
    return CloudEnvironment(
        settings=settings,
        lake=Lake(store, settings.gcs_raw_bucket),
        warehouse=Warehouse(bigquery_client(settings), settings),
    )


def clock_for(logical_date: date, from_samples: bool) -> AbstractContextManager:
    """A sample replay runs on the replayed day's clock; a real run on the wall clock."""
    return replaying(logical_date) if from_samples else nullcontext()


# --------------------------------------------------------------------------
# Commands - each returns an exit code: 0 success, 1 failure, 2 usage
# --------------------------------------------------------------------------


def command_init(env: CloudEnvironment) -> int:
    """Create every table and view; on the emulators the bucket and datasets too."""
    if env.settings.storage_emulator_host:
        client = env.lake.store._client  # noqa: SLF001 - emulator convenience only
        if client.lookup_bucket(env.settings.gcs_raw_bucket) is None:
            client.create_bucket(env.settings.gcs_raw_bucket)
    applied = env.warehouse.apply_schema()
    print(f"applied {len(applied)} BigQuery SQL file(s): {', '.join(applied)}")
    return 0


def command_ingest(
    env: CloudEnvironment, logical_date: date, from_samples: bool = False, only: str | None = None
) -> int:
    """Ask every source and write every answer to the lake."""
    context = CloudContext(
        lake=env.lake, logical_date=logical_date, settings=env.settings, from_samples=from_samples
    )
    try:
        summary = ingest_all(context, env.run_log, only=only)
    except ValueError as exc:  # a missing API key, reported without a traceback
        print(f"ERROR: {exc}", file=sys.stderr)
        if not from_samples:
            print(
                "       or run with --from-samples to replay the committed answers.",
                file=sys.stderr,
            )
        return 1
    for result in summary.results:
        print(f"  {result.source:<20} {result.summary}")
        for line in result.lines or []:
            print(f"      {line}")
    print(f"ingest to gs://{env.settings.gcs_raw_bucket}/raw/ for {logical_date}: OK")
    return 0


def command_load(env: CloudEnvironment, logical_date: date, everything: bool = False) -> int:
    """Copy one day (or every day) from the lake into the raw tables."""
    with recorded(env.run_log, "load_raw", logical_date) as run:
        loaded = env.warehouse.load_raw(env.lake, None if everything else [logical_date])
        run.add_counts(loaded=sum(loaded.values()))
    for table, rows in loaded.items():
        print(f"  raw.{table:<16} {rows:>6} row(s) loaded")
    scope = "every day in the lake" if everything else str(logical_date)
    if not any(loaded.values()):
        print(f"ERROR: the lake holds no answer for {scope} - run `ingest` first", file=sys.stderr)
        return 1
    print(f"load for {scope}: OK")
    return 0


def command_transform(env: CloudEnvironment, logical_date: date, from_samples: bool = False) -> int:
    """Raw -> staging -> curated in BigQuery, chain by chain."""
    with recorded(env.run_log, "transform_curated", logical_date) as run:
        result = env.warehouse.transform(logical_date, sample_replay=from_samples)
        run.add_counts(loaded=sum(result.row_counts.values()))
    for table, count in result.row_counts.items():
        print(f"  {table:<32} {count:>7} rows")
    print(
        f"  bookmaker events matched: {result.events_matched}, "
        f"unmatched: {len(result.events_unmatched)}"
    )
    for label in result.events_unmatched:
        print(f"    unmatched: {label} - add an alias to bookmaker_team_aliases.csv")
    print(f"transform for {logical_date}: OK")
    return 0


def command_dq(env: CloudEnvironment, logical_date: date) -> int:
    """Run the checks, persist them, exit 1 on a CRITICAL failure."""
    with recorded(env.run_log, "data_quality", logical_date) as run:
        results = run_checks(env.warehouse, logical_date, run_id=run.run_id)
        run.add_counts(loaded=len(results))
    width = max(len(r.check.name) for r in results)
    blocking = 0
    for result in results:
        blocking += result.is_blocking
        status = "PASS" if result.passed else "FAIL"
        print(
            f"  [{status}] {result.check.name:<{width}}  {result.check.severity:<8} "
            f"{result.observed}"
        )
    passed = sum(r.passed for r in results)
    print(f"\ndata quality: {passed}/{len(results)} checks passed", end="")
    print(f", {blocking} CRITICAL failure(s)" if blocking else "")
    return 1 if blocking else 0


def command_run(env: CloudEnvironment, logical_date: date, from_samples: bool = False) -> int:
    """The daily sequence: ingest -> load -> transform -> dq."""
    steps = (
        ("ingest", lambda: command_ingest(env, logical_date, from_samples)),
        ("load", lambda: command_load(env, logical_date)),
        ("transform", lambda: command_transform(env, logical_date, from_samples)),
        ("data quality", lambda: command_dq(env, logical_date)),
    )
    for name, step in steps:
        print(f"\n=== {name} {logical_date} ===")
        code = step()
        if code != 0:
            print(f"\ncloud run FAILED at {name}", file=sys.stderr)
            return code
    print(f"\ncloud run for {logical_date}: OK")
    return 0


def command_backfill(
    env: CloudEnvironment, date_from: date, date_to: date, from_samples: bool = False
) -> int:
    """Ingest, load and transform every day of a range, then check once.

    A day's history partitions (forecast, snapshot) are rebuilt from what the
    lake holds for that day. The same honest limitation as locally: the APIs
    answer with today's state, so re-ingesting a past day re-labels today's
    answers; only a load + transform of days ingested on time reconstructs them.
    """
    if date_from > date_to:
        print("ERROR: --from must not be after --to", file=sys.stderr)
        return 2
    failures = 0
    day = date_from
    while day <= date_to:
        print(f"\n=== backfill {day} ===")
        with clock_for(day, from_samples):
            try:
                for step in (
                    lambda d=day: command_ingest(env, d, from_samples),
                    lambda d=day: command_load(env, d),
                    lambda d=day: command_transform(env, d, from_samples),
                ):
                    if step() != 0:
                        failures += 1
                        break
            except Exception as exc:  # noqa: BLE001 - one bad day must not stop the range
                failures += 1
                logger.error("backfill failed for %s: %s", day, exc)
        day += timedelta(days=1)
    with clock_for(date_to, from_samples):
        code = command_dq(env, date_to)
    total = (date_to - date_from).days + 1
    print(f"\nbackfill finished: {total - failures}/{total} days succeeded")
    return 1 if failures or code else 0


def command_verify(env: CloudEnvironment) -> int:
    """Run sql/bigquery/verify/*.sql; a `passed` column with FALSE fails the file."""
    failures = 0
    files = sql_files("verify")
    values = env.warehouse.values(bucket_uri=f"gs://{env.settings.gcs_raw_bucket}")
    for relative in files:
        print(f"\n=== {relative.rsplit('/', 1)[-1]} ===")
        rows = env.warehouse.query(render(read_sql(relative), values))
        columns = list(rows[0]) if rows else []
        print("  " + " | ".join(columns))
        for row in rows:
            print("  " + " | ".join(str(value) for value in row.values()))
        if "passed" in columns and any(row["passed"] is False for row in rows):
            failures += 1
            print("  -> FAILED")
    print(f"\nverification: {len(files) - failures}/{len(files)} queries passed")
    return 1 if failures else 0


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """The CLI's arguments."""
    parser = argparse.ArgumentParser(prog="deng.cloud", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the BigQuery tables and views (idempotent)")

    def dated(name: str, text: str) -> argparse.ArgumentParser:
        command = sub.add_parser(name, help=text)
        command.add_argument("--date", type=date.fromisoformat, help="logical date (default today)")
        command.add_argument(
            "--from-samples",
            action="store_true",
            help=f"replay the committed answers on their own clock (default date {SAMPLES_DATE})",
        )
        return command

    ingest = dated("ingest", "ask every source, write every answer to the lake")
    ingest.add_argument("--only", choices=SOURCE_NAMES, help="one source instead of all")
    load = dated("load", "copy one day from the lake into the raw tables")
    load.add_argument("--all", action="store_true", help="reload every day the lake holds")
    dated("transform", "raw -> staging -> curated in BigQuery")
    dated("dq", "run the data-quality checks")
    dated("run", "ingest, load, transform, dq")
    backfill = sub.add_parser("backfill", help="ingest, load and transform a range of days")
    backfill.add_argument("--from", dest="date_from", type=date.fromisoformat, required=True)
    backfill.add_argument("--to", dest="date_to", type=date.fromisoformat, required=True)
    backfill.add_argument("--from-samples", action="store_true", help="see `run --from-samples`")
    sub.add_parser("verify", help="run the verification queries")
    return parser


@contextmanager
def _logging(settings: Settings) -> Iterator[None]:
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    )
    yield


def main(argv: list[str] | None = None) -> int:
    """Parse the arguments and dispatch."""
    args = build_parser().parse_args(argv)
    settings = get_settings()
    with _logging(settings):
        try:
            env = connect_cloud(settings)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        if args.command == "init":
            return command_init(env)
        if args.command == "verify":
            return command_verify(env)
        if args.command == "backfill":
            return command_backfill(env, args.date_from, args.date_to, args.from_samples)

        logical_date = args.date or (SAMPLES_DATE if args.from_samples else pipeline_today())
        with clock_for(logical_date, args.from_samples):
            if args.command == "ingest":
                return command_ingest(env, logical_date, args.from_samples, args.only)
            if args.command == "load":
                return command_load(env, logical_date, everything=args.all)
            if args.command == "transform":
                return command_transform(env, logical_date, args.from_samples)
            if args.command == "dq":
                return command_dq(env, logical_date)
            if args.command == "run":
                return command_run(env, logical_date, args.from_samples)
    return 2
