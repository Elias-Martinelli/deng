"""The cloud pipeline as Dagster assets (ADR-007): sources -> lake -> raw -> curated -> checks.

    cloud/lake        every source's answers in the bucket          (python -m deng.cloud ingest)
    cloud/raw         the day's objects loaded into BigQuery raw    (... load)
    cloud/curated     staging, facts, dimensions, the snapshot      (... transform)
    cloud/dq_results  the checks, persisted; CRITICAL fails the run (... dq)

The same partitions as the local job - one per logical date - and the same
rules: transient errors (rate limits, 5xx, Google's 429/5xx, the network) are
retried 1 -> 2 -> 4 minutes, everything else fails at once. The assets call
the functions of `python -m deng.cloud`, so a scheduled run is the code a
reviewer runs by hand.

Built by a function, not at import time, because definitions.py owns the
partitions and the retry policy and only includes this when the cloud extra
is installed.
"""

# No `from __future__ import annotations`: Dagster inspects the context
# parameter's type at import time (see definitions.py).
from collections.abc import Callable
from datetime import date
from typing import Any

import dagster as dg
from dagster import AssetExecutionContext

from deng.config import get_settings
from deng.sources.http import RetryableApiError

TIMEZONE = "Europe/Zurich"

CLOUD_LAKE = dg.AssetKey(["cloud", "lake"])
CLOUD_RAW = dg.AssetKey(["cloud", "raw"])
CLOUD_CURATED = dg.AssetKey(["cloud", "curated"])
CLOUD_CHECKS = dg.AssetKey(["cloud", "dq_results"])


def cloud_transient_errors() -> tuple[type[BaseException], ...]:
    """What may be retried: the APIs' transient errors and Google's."""
    from deng.cloud.clients import transient_errors

    return (RetryableApiError, *transient_errors())


def run_cloud_step(name: str, step: Callable[..., int], *args: Any) -> None:
    """Call a cloud CLI command and translate its outcome for Dagster.

    Raises:
        dg.Failure: on a permanent error or a non-zero exit code; retries forbidden.
    """
    try:
        code = step(*args)
    except cloud_transient_errors():
        raise
    except Exception as exc:
        raise dg.Failure(
            description=f"{name} failed permanently: {type(exc).__name__}: {exc}",
            allow_retries=False,
        ) from exc
    if code != 0:
        raise dg.Failure(
            description=f"{name} exited with code {code} - see the step log for the reason",
            allow_retries=False,
        )


def _environment():
    from deng.cloud.cli import connect_cloud

    try:
        return connect_cloud(get_settings())
    except ValueError as exc:  # not configured: no retry can fix that
        raise dg.Failure(description=str(exc), allow_retries=False) from exc


def _day(context: AssetExecutionContext) -> date:
    return date.fromisoformat(context.partition_key)


def _samples() -> bool:
    return get_settings().ingest_source == "samples"


def cloud_is_configured() -> bool:
    """A project and a bucket are set (real or emulated) - else the schedule stays off."""
    settings = get_settings()
    return bool(settings.gcp_project_id and settings.gcs_raw_bucket)


def build_cloud_definitions(
    partitions: dg.PartitionsDefinition, retry_policy: dg.RetryPolicy
) -> tuple[list[Any], Any, dg.ScheduleDefinition]:
    """The four cloud assets, their daily job and its schedule."""
    from deng.cloud.cli import (
        clock_for,
        command_dq,
        command_ingest,
        command_init,
        command_load,
        command_transform,
    )

    @dg.asset(
        key=CLOUD_LAKE,
        partitions_def=partitions,
        retry_policy=retry_policy,
        group_name="cloud",
        kinds={"gcs"},
        description=(
            "Every source's answers for the logical date, written straight to the lake bucket "
            "(raw/<table>/ingestion_date=<day>/). Applies the BigQuery DDL first (idempotent)."
        ),
    )
    def cloud_lake(context: AssetExecutionContext) -> dg.MaterializeResult:
        env, day = _environment(), _day(context)
        with clock_for(day, _samples()):
            run_cloud_step("init", command_init, env)
            run_cloud_step("ingest", command_ingest, env, day, _samples())
        objects = sum(len(env.lake.list_answers(t, day)) for t in _raw_tables())
        return dg.MaterializeResult(
            metadata={"bucket": env.settings.gcs_raw_bucket, "objects_for_the_day": objects}
        )

    @dg.asset(
        key=CLOUD_RAW,
        deps=[CLOUD_LAKE],
        partitions_def=partitions,
        retry_policy=retry_policy,
        group_name="cloud",
        kinds={"bigquery"},
        description="The day's lake objects loaded into the raw tables: one partition replaced.",
    )
    def cloud_raw(context: AssetExecutionContext) -> dg.MaterializeResult:
        env, day = _environment(), _day(context)
        run_cloud_step("load", command_load, env, day)
        return dg.MaterializeResult(
            metadata={"raw.football_data": env.warehouse.count("raw.football_data")}
        )

    @dg.asset(
        key=CLOUD_CURATED,
        deps=[CLOUD_RAW],
        partitions_def=partitions,
        retry_policy=retry_policy,
        group_name="cloud",
        kinds={"bigquery"},
        description=(
            "raw -> staging -> curated in BigQuery: the star schema, the forecast and the "
            "day's partition of the training snapshot. Each chain is one transaction."
        ),
    )
    def cloud_curated(context: AssetExecutionContext) -> dg.MaterializeResult:
        env, day = _environment(), _day(context)
        with clock_for(day, _samples()):
            run_cloud_step("transform", command_transform, env, day, _samples())
        return dg.MaterializeResult(
            metadata={
                "fact_match": env.warehouse.count("curated.fact_match"),
                "fact_match_snapshot": env.warehouse.count("curated.fact_match_snapshot"),
            }
        )

    @dg.asset(
        key=CLOUD_CHECKS,
        deps=[CLOUD_CURATED],
        partitions_def=partitions,
        retry_policy=retry_policy,
        group_name="cloud",
        kinds={"bigquery"},
        description="The data-quality checks against BigQuery; a CRITICAL failure fails the run.",
    )
    def cloud_dq_results(context: AssetExecutionContext) -> dg.MaterializeResult:
        env, day = _environment(), _day(context)
        with clock_for(day, _samples()):
            run_cloud_step("data quality", command_dq, env, day)
        return dg.MaterializeResult(metadata={"logical_date": str(day)})

    job = dg.define_asset_job(
        name="cloud_daily_pipeline",
        selection=dg.AssetSelection.assets(cloud_lake, cloud_raw, cloud_curated, cloud_dq_results),
        description="sources -> lake -> BigQuery raw -> curated -> data quality, one logical date.",
    )
    # 06:30, half an hour after the local job: both ask football-data.org, whose
    # free tier allows 10 requests a minute for the account, not per job.
    schedule = dg.build_schedule_from_partitioned_job(
        job,
        hour_of_day=6,
        minute_of_hour=30,
        default_status=(
            dg.DefaultScheduleStatus.RUNNING
            if cloud_is_configured()
            else dg.DefaultScheduleStatus.STOPPED
        ),
    )
    return [cloud_lake, cloud_raw, cloud_curated, cloud_dq_results], job, schedule


def _raw_tables() -> tuple[str, ...]:
    from deng.cloud.lake import RAW_TABLES

    return RAW_TABLES
