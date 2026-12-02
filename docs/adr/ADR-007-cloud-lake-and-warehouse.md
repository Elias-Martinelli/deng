# ADR-007 – The cloud target: Cloud Storage lake, BigQuery warehouse, Terraform

Status: **ACCEPTED** (2 December 2026, final milestone). Refines the cloud row of
[ADR-003](ADR-003-raw-data-storage.md); settles the open points the ADR index
listed (transformation approach in BigQuery, warehouse model and grain,
partitioning and clustering).

## Context

The final milestone (§1.7) asks for Terraform that provisions a bucket and a
BigQuery dataset, an orchestrated pipeline from the sources to the cloud data
lake whose production path does not store data locally before the upload, a
transformation that reads the lake and builds curated BigQuery tables with a
stated grain, sensible partitioning and clustering, data-quality checks, failure
handling and safe reruns.

What constrained the design:

* **The local pipeline exists and is defended.** Its sources, plans, HTTP
  clients, retries and payload contracts are tested; rewriting them for the
  cloud would double the code a defence has to cover.
* **Free tier, two students.** BigQuery's 1 TB of queries and 10 GB of storage a
  month; under 1 GB of raw data per season and competition.
* **Peer reviewers may have no Google Cloud project.** The peer-reproducibility
  points (§2.4) need a path that runs without an account.
* **The training question is "what was known N days before kick-off?"** - the
  snapshot table planned since architecture v0.1.

## Decision

### 1. The lake: one object per question and day

One bucket, Hive-style names (`deng.cloud.lake`):

```text
raw/<table>/ingestion_date=<YYYY-MM-DD>/<key>.json     one API answer
raw/team_crest_images/<url hash>                       one crest image
```

`<table>` is the raw table the answer belongs to (`football_data`,
`osm_venues`, `team_crests`, `open_meteo`, `odds_api`), `<key>` names the
question (`competitions.CL.matches~season=2023`, `venue-546`, `team-86`). The
name is **deterministic per question and day** - the same key as the local
`UNIQUE (source, endpoint, request_params, ingestion_date)`: a rerun overwrites
the object, a new day adds one. Odds are keyed by their fetch time as well,
because the intraday history is the data (ADR-005). Each object is one line of
JSON: an *envelope* with the provenance (source, endpoint, parameters, URL,
run, receipt time, hash) and the payload exactly as received - the form a
BigQuery load job reads. Versioning keeps an overwritten answer for 30 days.

ADR-003 had proposed `<run_id>.json` file names. Rejected on implementation: a
rerun would add a second object for the same question and day, and every reader
would have to deduplicate. A deterministic name makes idempotency a property of
the storage, not of each query.

### 2. The production path: source → memory → bucket

`deng.cloud.ingest` runs the same five sources through the same plans,
clients and contracts as the local ingestion (imported, not copied). Only two
things differ: the answer is written to the bucket instead of PostgreSQL, and
the questions the planning asks ("which matches are coming up, where are they
played, which crests are missing, when did we last spend an odds credit") are
answered by the lake (`deng.cloud.lake_reads`) - never by BigQuery's staging or
curated tables. `tests/test_layering.py` enforces that rule for both targets.
Football and weather answers are validated completely before the first object
of the day is written, so a contract violation leaves no half day in the lake.

### 3. Loading: land, then swap one partition

`deng.cloud.warehouse.load_raw` loads one ingestion date's objects with a load
job (free) into `<table>__landing`, then one transaction deletes that date's
partition of the raw table and inserts the landing rows. Loading a day twice
leaves it as it was; `load --all` rebuilds the whole raw zone from the bucket.

Alternatives: *external tables* over the bucket (rejected - every query rereads
the objects, JSON columns in external tables are limited, and there is no
"replace this day" semantics); *a load job with a partition decorator and
WRITE_TRUNCATE* (the canonical one-step idiom - rejected only because the
BigQuery emulator ignores decorators, which would leave the reviewers' path
untested; land-and-swap has the same effect and is testable).

### 4. Transformation: one SQL file per table slice, one transaction per chain

`sql/bigquery/transform/` mirrors the star-schema files of `sql/transform/`
one to one - same number, same table - adds `215_dim_date` and
`510_fact_match_snapshot`, and leaves the multi-league export (450-500) local
(§10). Every file
owns one slice of one table - the whole table for current state, one date
partition for history - and replaces exactly that slice (`DELETE` + `INSERT`).
The runner wraps each chain (football, weather, odds, snapshot) into one
multi-statement transaction, so a failure leaves the previous product in place.

* **Current state** (staging, dimensions, `fact_match`, form, weather, odds) is
  rebuilt from the whole raw zone on every run: newest knowledge wins by
  construction, a rerun of any date gives the same table, and a backfill of an
  old date cannot roll it back - the local upsert needs a "newer only" guard
  for that, a rebuild needs none.
* **History** (`fact_match_prediction`, `fact_match_snapshot`) is one partition
  per logical date, rebuilt only from what the lake held on that day, so
  rebuilding an old partition reproduces it.

`MERGE` was planned (backlog 10.2) and dropped: every current-state row is
recomputed each run anyway (form, odds windows), so a merge would update every
row; it needs a deduplicated source, adding a step; and the emulator only merges
from tables. Delete-and-insert of an owned slice is simpler to reason about for
reruns. dbt was not introduced: one more tool to defend for twenty SQL files.

### 5. The warehouse model

Four datasets, `<prefix>_raw`, `_staging`, `_curated`, `_meta` - the zones of
the local schemas, and an IAM boundary: consumers get read access to curated
only. The curated star schema has the dimensions `dim_team`, `dim_venue` and
the new `dim_date`, the facts `fact_match` (the label), `fact_team_match_form`,
`fact_match_weather`, `fact_bookmaker_odds`, `fact_match_prediction`, and the
training table **`fact_match_snapshot`: one row per upcoming match per run
date**, with the view `training_snapshot` joining the eventual label. Grains are
in every table's description and in [docs/data-model.md](../data-model.md).

Partitioning and clustering follow the two ways the data is read:

| Table | Partition | Cluster | Query pattern it serves |
|---|---|---|---|
| raw tables | `ingestion_date` (day) | endpoint / venue / team / request | a load replaces one day; "what was stored on day D" |
| `fact_match`, form, weather, odds | `match_date` (month) | competition, team, match ids | a season or month of matches; one team's matches; one match's odds |
| `fact_match_prediction` | `as_of_date` (day) | `match_id` | the forecast as of a run date; a run replaces only its day |
| `fact_match_snapshot` | `snapshot_date` (day) | `days_to_kickoff`, `match_id` | "what was known on D" prunes partitions; "N days before kick-off" prunes blocks |
| `staging.standings`, `weather_forecast` | `ingestion_date` (day) | season/team, venue/hour | the table or forecast as observed on a day |
| dimensions, small staging tables | none | the key | far below the size where a partition pays off |
| `meta.pipeline_runs`, `dq_results` | run date | step / check | "did yesterday's run succeed, and was its data good?" |

Month, not day, for the match facts: a season spans about ten partitions, and a
day-partition would hold a handful of rows.

### 6. SQL rendering

Dataset names cannot be query parameters, so the SQL files carry placeholders
(`{{ curated }}`) that `deng.cloud.sql` fills from validated settings. Dates and
timestamps are rendered as typed literals from Python values (`DATE
'2026-09-23'`), and any string from outside goes through one escaping function
tested against hostile input. Query parameters were dropped altogether because
the emulator mishandles DATE and FLOAT64 parameters - one mechanism that behaves
the same on both engines.

### 7. Identity and security

Terraform creates a service account with `roles/storage.objectUser` on the one
bucket, `roles/bigquery.dataEditor` on the four datasets and
`roles/bigquery.jobUser` on the project - nothing project-wide beyond starting
jobs. Operators **impersonate** it (`gcloud auth application-default login
--impersonate-service-account=...`); no key file is created anywhere, so none
can reach git, an image or the Terraform state. The bucket enforces uniform
access and public-access prevention.

### 8. Orchestration

The cloud job joins the existing Dagster code location: four assets (`cloud/lake`
→ `cloud/raw` → `cloud/curated` → `cloud/dq_results`), the same daily
partitions, the same transient-only retry policy extended to Google's 429/5xx,
scheduled at 06:30 - half an hour after the local job, because both share
football-data.org's per-account rate limit. The schedule starts only when a
project and a bucket are configured.

### 9. Reproducible without a Google account

`make cloud-demo` runs the cloud path against fake-gcs-server and
bigquery-emulator in Docker Compose; CI runs it on every push, together with
`terraform validate`. The integration tests compare the BigQuery product with
the PostgreSQL product of the same day - one pipeline, two targets, the same
numbers. The SQL is written to the intersection of both engines; the emulator's
gaps that shaped it are listed in
[evidence/cloud-pipeline-run.md](../evidence/cloud-pipeline-run.md).

### 10. Scope

The wide multi-league training export of ADR-006 (rolling 3/5/10 windows, team
context, world ranking) stays a PostgreSQL product; the cloud warehouse carries
the star schema and the snapshot training table for every competition ingested.
The optional team-context CSV and the FootballDatabase ranking feed only that
export and are not ingested on the cloud path.

## Advantages

* One set of sources, contracts and tests for both targets; the cloud adds
  storage and SQL, not a second ingestion.
* Idempotency lives in the storage layout (deterministic names, owned slices),
  not in every query.
* The warehouse is disposable: the bucket is the system of record.
* Peer reviewers and CI run the cloud path without credentials.

## Disadvantages

* Current state is recomputed from the whole raw zone every run: the scan grows
  with the history (under 1 GB per season and competition, measured in
  [data-sources.md](../data-sources.md) - inside the free tier for several
  seasons, but linear). The next step at scale is the newest answer per question
  only, or incremental staging per partition.
* Two SQL dialects to keep in step; the parity test is what keeps them honest.
* The emulator is not BigQuery: a statement it accepts can still fail on
  BigQuery, and the other way round. Evidence of a real run is the runbook's
  job ([cloud-runbook.md](../cloud-runbook.md)).

## Consequences

* `make tf-apply` → `make tf-output` into `.env` → `make cloud-init` →
  `make cloud-run-samples` is the reviewer's cloud path; `make cloud-demo` the
  one without an account.
* New tables (`dim_date`, `fact_match_snapshot`) exist in BigQuery only; the
  dashboard keeps reading PostgreSQL.
