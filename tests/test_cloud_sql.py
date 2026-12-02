"""Rendering of the BigQuery SQL files (deng.cloud.sql) - no cloud access needed.

Claims defended: a placeholder without a value fails instead of reaching
BigQuery, every Python value becomes a literal of the right type, and a string
from outside - a bookmaker's team name, an exception text - cannot break out of
its literal. The last claim is checked against the BigQuery emulator as well
(tests/test_cloud_emulator_integration.py).
"""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from deng.cloud.sql import RenderError, dataset_reference, literal, render, sql_files


def test_render_replaces_every_placeholder_and_tolerates_spacing():
    sql = "SELECT * FROM {{raw}}.t WHERE d = {{ logical_date }} AND x = {{  raw  }}.y"
    assert render(sql, {"raw": "`p`.r", "logical_date": "DATE '2026-09-23'"}) == (
        "SELECT * FROM `p`.r.t WHERE d = DATE '2026-09-23' AND x = `p`.r.y"
    )


def test_a_placeholder_without_a_value_fails_loudly():
    with pytest.raises(RenderError, match="curated"):
        render("SELECT 1 FROM {{ curated }}.x", {"raw": "`p`.r"})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "NULL"),
        (True, "TRUE"),
        (False, "FALSE"),
        (144, "144"),
        (-3, "CAST('-3' AS INT64)"),
        (0.25, "CAST('0.25' AS FLOAT64)"),
        (Decimal("2.150"), "NUMERIC '2.150'"),
        (date(2026, 9, 23), "DATE '2026-09-23'"),
        ("Bodø/Glimt", '"Bodø/Glimt"'),
    ],
)
def test_literals_carry_their_type(value, expected):
    assert literal(value) == expected


def test_a_timestamp_literal_is_always_utc():
    zurich = timezone(timedelta(hours=2))
    assert literal(datetime(2026, 9, 23, 6, 0, tzinfo=zurich)) == (
        "TIMESTAMP '2026-09-23 04:00:00.000000+00'"
    )


@pytest.mark.parametrize("value", [datetime(2026, 9, 23, 6, 0), float("nan"), float("inf")])
def test_values_that_would_silently_change_meaning_are_refused(value):
    with pytest.raises(ValueError):
        literal(value)


def test_an_unknown_type_is_refused():
    with pytest.raises(TypeError):
        literal(object())


@pytest.mark.parametrize(
    "hostile",
    [
        'x"; DROP TABLE raw.football_data; --',
        "it's \\ a \\\" mix",
        "line\nbreak\r\tand\x00null\x1fcontrols",
        "`backtick` and 'single' quotes",
        "Fenerbahçe ⚽ 🏆",
    ],
)
def test_a_hostile_string_stays_one_literal(hostile):
    rendered = literal(hostile)
    # One double-quoted literal: starts and ends with the quote, every inner
    # quote and backslash escaped, no raw line break left in the SQL text.
    assert rendered.startswith('"') and rendered.endswith('"')
    assert "\n" not in rendered and "\r" not in rendered
    inner = rendered[1:-1].replace("\\\\", "")
    assert '"' not in inner.replace('\\"', "")
    # And it means exactly the original string again.
    assert json.loads(rendered) == hostile


def test_dataset_references_accept_identifiers_only():
    assert (
        dataset_reference("deng-hs26", "cl_intelligence_raw") == "`deng-hs26`.cl_intelligence_raw"
    )
    with pytest.raises(ValueError):
        dataset_reference("deng-hs26`; x", "raw")
    with pytest.raises(ValueError):
        dataset_reference("deng-hs26", "raw.x")


def test_every_bigquery_sql_folder_is_found_in_order():
    for folder in ("schema", "transform", "verify"):
        files = sql_files(folder)
        assert files, folder
        assert files == sorted(files)
