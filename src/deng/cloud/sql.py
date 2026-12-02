"""Turning the BigQuery SQL files into executable statements.

The files under sql/bigquery/ contain two kinds of placeholders, and nothing
else is ever put into SQL text:

* **Dataset references** - `{{ raw }}.football_data`. BigQuery has no
  parameters for identifiers, and the four datasets carry a configurable
  prefix and live in the configured project. Their names are validated by
  the settings (letters, digits, underscore) before they get here.
* **Typed literals** - `{{ logical_date }}` becomes `DATE '2026-09-23'`,
  `{{ now }}` becomes `TIMESTAMP '...'`. They are produced by `literal()`
  from Python values, never from raw strings a caller passes in.

Why literals and not query parameters: dataset names cannot be parameters
anyway, and the BigQuery emulator that lets a reviewer run the cloud path
without a Google account mishandles DATE and FLOAT64 parameters. One rendering
mechanism that behaves the same in both places beats two. Strings coming from
outside (an API's team name, an exception text) go through `literal()`, whose
escaping is the JSON encoder's - a subset of GoogleSQL's string escapes - and
is tested against hostile input in tests/test_cloud_sql.py.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from deng.files import project_file

PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
DATASET = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,1023}")

BIGQUERY_SQL_DIR = Path("sql") / "bigquery"


class RenderError(KeyError):
    """A placeholder in a SQL file has no value - a bug, never a data problem."""


def render(template: str, values: Mapping[str, str]) -> str:
    """Replace every `{{ name }}` with its value; an unknown name is an error.

    Args:
        template: SQL text with placeholders.
        values: Already-rendered SQL fragments (dataset references, literals).

    Raises:
        RenderError: when the template uses a name `values` does not have, so a
            typo fails the run instead of sending `{{ raw }}` to BigQuery.
    """

    def substitute(found: re.Match[str]) -> str:
        name = found.group(1)
        if name not in values:
            raise RenderError(f"no value for the placeholder {{{{ {name} }}}}")
        return values[name]

    return PLACEHOLDER.sub(substitute, template)


def literal(value: Any) -> str:
    """A Python value as a GoogleSQL literal of the matching type.

    Raises:
        TypeError: for a type without a literal form here.
        ValueError: for a naive datetime or a non-finite float - both would
            silently mean something else in BigQuery.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        # A negative literal goes through a cast: the emulator mis-parses
        # unary minus in some positions, BigQuery treats both the same.
        return str(value) if value >= 0 else f"CAST('{value}' AS INT64)"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"no SQL literal for {value!r}")
        return f"CAST('{value!r}' AS FLOAT64)"
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"no SQL literal for {value!r}")
        return f"NUMERIC '{value}'"
    # datetime before date: a datetime *is* a date in Python.
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("a TIMESTAMP literal needs an aware datetime")
        utc = value.astimezone(timezone.utc)
        return f"TIMESTAMP '{utc:%Y-%m-%d %H:%M:%S.%f}+00'"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    if isinstance(value, str):
        # json.dumps escapes ", \ and every control character with sequences
        # GoogleSQL also understands; ensure_ascii=False leaves other Unicode
        # as it is (no \ud83d surrogate pairs, which GoogleSQL would reject).
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"no SQL literal for {type(value).__name__}")


def dataset_reference(project: str, dataset: str) -> str:
    """`project`.dataset - quoted project (it may contain hyphens), plain dataset.

    Raises:
        ValueError: if either name could carry anything but an identifier.
    """
    if not PROJECT_ID.fullmatch(project):
        raise ValueError(f"not a project ID: {project!r}")
    if not DATASET.fullmatch(dataset):
        raise ValueError(f"not a dataset name: {dataset!r}")
    return f"`{project}`.{dataset}"


def read_sql(relative: str | Path) -> str:
    """The text of a file under sql/bigquery/."""
    return project_file(BIGQUERY_SQL_DIR / relative).read_text(encoding="utf-8")


def sql_files(folder: str) -> list[str]:
    """The files of one folder under sql/bigquery/, in name (= execution) order."""
    directory = project_file(BIGQUERY_SQL_DIR / folder)
    return [f"{folder}/{path.name}" for path in sorted(directory.glob("*.sql"))]
