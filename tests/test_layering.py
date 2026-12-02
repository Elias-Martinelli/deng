"""The architecture rule, as a test.

    Ingestion may read the APIs, the files under data/ and the raw zone.
    It may never read what the transformation built (staging, curated).

That is what makes "ingest everything first, transform afterwards" true rather
than intended: if an ingestion step needed a curated table, the transformation
would have to run in the middle of ingestion - which is exactly the shape this
project moved away from.

The test greps the ingestion code for table names of the later layers. It is
deliberately dumb: a rule a reader can check by eye in three seconds is worth
more here than a clever import graph.
"""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "deng"
INGESTION_DIRS = [SRC / "sources", SRC / "ingestion"]
# The cloud ingestion obeys the same rule: it reads the APIs, data/ and the
# lake - never BigQuery's staging or curated datasets (ADR-007).
CLOUD_INGESTION_FILES = [SRC / "cloud" / name for name in ("ingest.py", "lake.py", "lake_reads.py")]

# Table references of the transformed layers, e.g. "curated.fact_match".
FORBIDDEN = re.compile(r"\b(staging|curated)\.[a-z_]+")
# ... and their BigQuery spelling, e.g. "{{ curated }}.fact_match".
CLOUD_FORBIDDEN = re.compile(r"\{\{\s*(staging|curated)\s*\}\}")


def offending_lines() -> list[str]:
    hits = []
    paths = [p for d in INGESTION_DIRS for p in sorted(d.rglob("*.py"))] + CLOUD_INGESTION_FILES
    for path in paths:
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if FORBIDDEN.search(line) or CLOUD_FORBIDDEN.search(line):
                hits.append(f"{path.relative_to(SRC)}:{number}: {line.strip()}")
    return hits


def test_ingestion_never_reads_staging_or_curated():
    hits = offending_lines()
    assert hits == [], "ingestion must read only the APIs, data/ and the raw zone:\n" + "\n".join(
        hits
    )
