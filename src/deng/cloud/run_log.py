"""The cloud run log: one row per step in `<prefix>_meta.pipeline_runs`.

The same contract as the local meta.pipeline_runs (deng.database.run_log): a
row is written as RUNNING before the step does anything, then closed as SUCCESS
or FAILED with the error text. A failed run stays visible instead of
disappearing, and "did yesterday's cloud run succeed?" is a query in BigQuery.

The log is an interface with two implementations: BigQuery for real runs, a
list for the unit tests of the ingestion.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Protocol

from deng.cloud.sql import literal

logger = logging.getLogger(__name__)


@dataclass
class CloudRun:
    """One execution of one step for one logical date."""

    pipeline_name: str
    logical_date: date
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    rows_extracted: int = 0
    rows_loaded: int = 0
    rows_updated: int = 0

    def add_counts(self, extracted: int = 0, loaded: int = 0, updated: int = 0) -> None:
        """Accumulate what the step reports."""
        self.rows_extracted += extracted
        self.rows_loaded += loaded
        self.rows_updated += updated


class RunLog(Protocol):
    """Where runs are recorded."""

    def start(self, run: CloudRun) -> None:
        """Record the run as RUNNING."""

    def finish(self, run: CloudRun, status: str, error_message: str | None) -> None:
        """Close the run as SUCCESS or FAILED."""


class BigQueryRunLog:
    """Writes the runs to <prefix>_meta.pipeline_runs.

    One INSERT when a step starts and one UPDATE when it ends - DML, not the
    streaming API: streamed rows could not be updated for a while afterwards.
    The UPDATE filters on logical_date as well, the partition column, so it
    touches one partition only.
    """

    def __init__(self, warehouse: Any) -> None:
        """Bind to a deng.cloud.warehouse.Warehouse."""
        self.warehouse = warehouse

    def _table(self) -> str:
        return f"{self.warehouse.datasets.references()['meta']}.pipeline_runs"

    def start(self, run: CloudRun) -> None:
        """INSERT the RUNNING row."""
        self.warehouse.query(
            f"INSERT INTO {self._table()} (run_id, pipeline_name, logical_date, started_at, "
            "status, rows_extracted, rows_loaded, rows_updated) VALUES ("
            f"{literal(run.run_id)}, {literal(run.pipeline_name)}, {literal(run.logical_date)}, "
            f"{literal(run.started_at)}, 'RUNNING', 0, 0, 0)"
        )

    def finish(self, run: CloudRun, status: str, error_message: str | None) -> None:
        """UPDATE it to SUCCESS or FAILED, with the counts and the error text."""
        self.warehouse.query(
            f"UPDATE {self._table()} SET finished_at = CURRENT_TIMESTAMP(), "
            f"status = {literal(status)}, error_message = {literal(error_message)}, "
            f"rows_extracted = {literal(run.rows_extracted)}, "
            f"rows_loaded = {literal(run.rows_loaded)}, "
            f"rows_updated = {literal(run.rows_updated)} "
            f"WHERE run_id = {literal(run.run_id)} AND logical_date = {literal(run.logical_date)}"
        )


class MemoryRunLog:
    """Keeps the runs in a list - for tests and dry runs."""

    def __init__(self) -> None:
        """Start empty."""
        self.runs: list[tuple[CloudRun, str, str | None]] = []

    def start(self, run: CloudRun) -> None:
        """Nothing to do before the end."""

    def finish(self, run: CloudRun, status: str, error_message: str | None) -> None:
        """Remember the outcome."""
        self.runs.append((run, status, error_message))


@contextmanager
def recorded(log: RunLog, pipeline_name: str, logical_date: date) -> Iterator[CloudRun]:
    """Run a block as one recorded step; the exception is never swallowed."""
    run = CloudRun(pipeline_name=pipeline_name, logical_date=logical_date)
    log.start(run)
    logger.info("cloud run %s started (%s, %s)", run.run_id, pipeline_name, logical_date)
    try:
        yield run
    except BaseException as exc:
        try:
            log.finish(run, "FAILED", f"{type(exc).__name__}: {exc}"[:2000])
        except Exception:  # noqa: BLE001 - the step's own error is the one to report
            logger.exception("could not record the failure of run %s", run.run_id)
        raise
    log.finish(run, "SUCCESS", None)
    logger.info("cloud run %s finished: SUCCESS", run.run_id)
