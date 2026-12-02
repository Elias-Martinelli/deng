"""The cloud path of the pipeline: a Cloud Storage data lake and a BigQuery warehouse.

    python -m deng.cloud init        create the BigQuery tables and views (idempotent)
    python -m deng.cloud ingest      ask every source, write every answer to the lake
    python -m deng.cloud load        lake -> raw tables, one ingestion date at a time
    python -m deng.cloud transform   raw -> staging -> curated, in BigQuery SQL
    python -m deng.cloud dq          the data-quality checks, persisted in BigQuery
    python -m deng.cloud run         all four in that order

The same pipeline as `python -m deng.pipeline`, with another target (ADR-007):
the sources, their plans, their HTTP clients and their payload contracts are
shared; what differs is where an answer is stored (an object in the bucket
instead of a JSONB row) and the SQL dialect of the warehouse. The production
ingestion path is source -> memory -> bucket: nothing is written to a local
disk or database on the way.

Kept behind the optional `cloud` extra, like the orchestrator: the local
pipeline never imports this package.
"""

import importlib.util


def extra_installed() -> bool:
    """True when the Google client libraries of the `cloud` extra are importable.

    Asked without importing them. `find_spec` of a dotted name imports the
    parent packages and raises - rather than answering None - when
    `google.cloud` itself is missing, which is exactly the case of an install
    without the extra.
    """
    try:
        return all(
            importlib.util.find_spec(name) is not None
            for name in ("google.cloud.storage", "google.cloud.bigquery")
        )
    except (ModuleNotFoundError, ValueError):
        return False
