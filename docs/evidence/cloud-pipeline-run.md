# Evidence: cloud pipeline - Terraform, data lake, BigQuery

Recorded on **2 December 2026**. Every block below is verbatim console output;
the pipeline's own `INFO` log lines (timestamped) are left out, nothing else.

Where each part ran:

| Part | Ran against | Section |
|---|---|---|
| Terraform | `terraform validate` and an offline `terraform plan` (Terraform 1.16.7, google provider 8.12.0) - no Google account in the recording environment | [1](#1-infrastructure-terraform) |
| The pipeline | Cloud Storage and BigQuery **emulators** in Docker Compose: `fsouza/fake-gcs-server:1.56.1`, `ghcr.io/goccy/bigquery-emulator:0.8.1` | [2](#2-first-run-make-cloud-demo) - [7](#7-one-pipeline-two-targets) |
| The course's Google Cloud project | **not recorded yet** - the [cloud runbook](../cloud-runbook.md) runs it and writes `docs/evidence/cloud-gcp-run.md` | [9](#9-still-to-record-the-run-in-the-course-project) |

What the emulators prove, and what only a real project can:
[section 8](#8-what-the-emulator-proves-and-what-it-does-not).

Reproduce everything below without a Google account:

```bash
make setup-cloud            # the cloud extra (Cloud Storage + BigQuery clients)
make tf-validate            # needs Terraform >= 1.6
make cloud-demo             # emulators up, init, the samples' day, verification
make test-cloud             # the 12 integration tests
make cloud-emulators-down   # they keep everything in memory
```

## 1. Infrastructure: Terraform

```console
$ make tf-validate
terraform -chdir=terraform fmt -check -recursive
terraform -chdir=terraform init -backend=false -input=false >/dev/null
terraform -chdir=terraform validate
Success! The configuration is valid.
```

The plan, made offline: a placeholder token and `-refresh=false`, so Terraform
computes what `apply` would create without calling a Google API. It shows
exactly what the code asks for; whether a real project grants it is the
runbook's job.

```console
$ cd terraform && GOOGLE_OAUTH_ACCESS_TOKEN=offline-plan-no-api-calls \
    terraform plan -refresh=false -lock=false \
    -var project_id=deng-hs26-demo -var 'pipeline_operators=["user:operator@example.com"]'
  # google_bigquery_dataset.zone["curated"] will be created
  # google_bigquery_dataset.zone["meta"] will be created
  # google_bigquery_dataset.zone["raw"] will be created
  # google_bigquery_dataset.zone["staging"] will be created
  # google_bigquery_dataset_iam_member.pipeline_data_editor["curated"] will be created
  # google_bigquery_dataset_iam_member.pipeline_data_editor["meta"] will be created
  # google_bigquery_dataset_iam_member.pipeline_data_editor["raw"] will be created
  # google_bigquery_dataset_iam_member.pipeline_data_editor["staging"] will be created
  # google_project_iam_member.pipeline_job_user will be created
  # google_project_service.required["bigquery.googleapis.com"] will be created
  # google_project_service.required["iam.googleapis.com"] will be created
  # google_project_service.required["iamcredentials.googleapis.com"] will be created
  # google_project_service.required["storage.googleapis.com"] will be created
  # google_service_account.pipeline will be created
  # google_service_account_iam_member.operators_impersonate["user:operator@example.com"] will be created
  # google_storage_bucket.lake will be created
  # google_storage_bucket_iam_member.pipeline_objects will be created
Plan: 17 to add, 0 to change, 0 to destroy.
```

The attributes that carry a decision (excerpt of the same plan):

```console
  # google_storage_bucket.lake will be created
      + force_destroy               = false
      + location                    = "EUROPE-WEST6"
      + name                        = "deng-hs26-demo-deng-lake"
      + public_access_prevention    = "enforced"
      + uniform_bucket_level_access = true
      + lifecycle_rule {
          + action {
              + type          = "Delete"
          + condition {
              + days_since_noncurrent_time = 30
              + with_state                 = "ARCHIVED"
      + versioning {
          + enabled = true

  # google_bigquery_dataset_iam_member.pipeline_data_editor["raw"] will be created
      + dataset_id = "cl_intelligence_raw"
      + member     = "serviceAccount:deng-pipeline@deng-hs26-demo.iam.gserviceaccount.com"
      + role       = "roles/bigquery.dataEditor"

  # google_project_iam_member.pipeline_job_user will be created
      + role    = "roles/bigquery.jobUser"

  # google_storage_bucket_iam_member.pipeline_objects will be created
      + bucket = "deng-hs26-demo-deng-lake"
      + role   = "roles/storage.objectUser"

  # google_service_account_iam_member.operators_impersonate["user:operator@example.com"] will be created
      + role               = "roles/iam.serviceAccountTokenCreator"
```

Least privilege, readable in the plan: object access on one bucket, table
access on the four datasets, the right to start query jobs - and no key: no
`google_service_account_key` resource exists. Operators impersonate the account.

## 2. First run: `make cloud-demo`

Fresh emulators, the samples' day (23 September 2026, the clock pinned to it).
37 seconds from `docker compose up` to the last verification query.

```console
$ make cloud-demo
docker compose --profile cloud-emulators up -d gcs-emulator bigquery-emulator
 Container deng-gcs-emulator Started
 Container deng-bigquery-emulator Started
waiting for the emulators...
Cloud Storage and BigQuery emulators are up.
... python -m deng.cloud init
applied 5 BigQuery SQL file(s): 010_raw_tables.sql, 020_meta_tables.sql, 030_staging_tables.sql, 040_curated_tables.sql, 050_views.sql
... python -m deng.cloud run --from-samples

=== ingest 2026-09-23 ===
  football-data.org    4 payload(s), 228 records, 0 cached endpoint(s)
      competition          INSERTED  records=47 hash=ccad28e735b0
      teams                INSERTED  records=36 hash=fccb2862341b
      standings            INSERTED  records=1 hash=e60484a8d440
      matches              INSERTED  records=144 hash=1e5a13475e9d
  openstreetmap.org    36 stadium(s) looked up
  club crests          skipped: a sample run downloads nothing
  open-meteo.com       0/0 venue forecast(s) stored
  the-odds-api.com     soccer_uefa_champs_league: 2 sample fetch(es) stored; soccer_epl: 0 sample fetch(es) stored; ... (8 sports)
ingest to gs://deng-local-lake/raw/ for 2026-09-23: OK

=== load 2026-09-23 ===
  raw.football_data         4 row(s) loaded
  raw.osm_venues           36 row(s) loaded
  raw.team_crests           0 row(s) loaded
  raw.open_meteo            0 row(s) loaded
  raw.odds_api              2 row(s) loaded
load for 2026-09-23: OK

=== transform 2026-09-23 ===
  staging.matches                      144 rows
  staging.teams                         36 rows
  staging.standings                     36 rows
  staging.venues                        36 rows
  staging.weather_forecast               0 rows
  staging.bookmaker_odds               428 rows
  staging.odds_event_match              18 rows
  curated.dim_team                      36 rows
  curated.dim_venue                     36 rows
  curated.dim_date                     730 rows
  curated.fact_match                   144 rows
  curated.fact_team_match_form         288 rows
  curated.fact_match_weather           144 rows
  curated.fact_match_prediction        144 rows
  curated.fact_bookmaker_odds           87 rows
  curated.fact_match_snapshot          126 rows
  bookmaker events matched: 18, unmatched: 0
transform for 2026-09-23: OK

=== data quality 2026-09-23 ===
  [PASS] fact_match_not_empty                 CRITICAL 144
  [PASS] match_id_unique                      CRITICAL 0
  [PASS] no_match_lost_in_transformation      CRITICAL 144 staged / 144 curated
  [PASS] teams_differ                         CRITICAL 0
  [PASS] finished_matches_have_an_outcome     CRITICAL 0
  [PASS] outcome_matches_the_goals            CRITICAL 0
  [PASS] goals_are_plausible                  WARNING  0
  [PASS] every_match_has_two_form_rows        CRITICAL 0
  [PASS] form_counts_add_up                   CRITICAL 0
  [PASS] form_uses_no_future_matches          CRITICAL 0
  [FAIL] form_window_is_well_populated        WARNING  0% with >= 3 matches
  [PASS] dim_team_complete                    CRITICAL 0
  [PASS] every_match_has_a_weather_row        CRITICAL 0
  [PASS] weather_fetched_before_kickoff       CRITICAL 0
  [PASS] weather_values_plausible             CRITICAL 0
  [PASS] no_forecast_missing_inside_horizon   WARNING  0 match(es) MISSING
  [PASS] every_team_has_a_venue_row           WARNING  0 team(s) without a venue row
  [PASS] prediction_for_every_match           CRITICAL 0 match(es) without a forecast
  [PASS] prediction_probabilities_sum_to_one  CRITICAL 0
  [PASS] odds_fair_probabilities_sum_to_one   CRITICAL 0
  [PASS] odds_prices_plausible                WARNING  0
  [PASS] odds_events_resolved_to_fixtures     WARNING   (0 unmatched)
  [PASS] odds_fresh_before_kickoff            WARNING  newest fetch 2026-09-22 08:00
  [FAIL] every_team_has_a_crest               WARNING  36 team(s) without a crest
  [PASS] snapshot_one_row_per_match_and_day   CRITICAL 0
  [PASS] snapshot_only_upcoming_matches       CRITICAL 0
  [PASS] snapshot_form_known_on_snapshot_day  CRITICAL 0
  [PASS] snapshot_features_before_kickoff     CRITICAL 0
  [PASS] snapshot_written_for_the_day         WARNING  126 snapshot row(s) for 2026-09-23, 126 upcoming match(es)

data quality: 27/29 checks passed

cloud run for 2026-09-23: OK
... python -m deng.cloud verify

=== 010_lake_and_raw.sql ===
  check_name | observed | passed
  raw payloads present | 4 | True
  four current endpoints per competition | 1 complete competition/source group(s) | True
  no duplicate business keys | 0 | True
  match payload carries matches | 144 | True
  every raw row belongs to a known run | 0 | True
  lake objects behind the raw zone | gs://deng-local-lake/raw/ - 1 ingestion day(s) | True

=== 020_run_log.sql ===
  check_name | observed | passed
  at least one run recorded | 8 | True
  newest run of every step succeeded | data_quality=SUCCESS, fetch_crests=SUCCESS, ingest_football_raw=SUCCESS, ingest_odds=SUCCESS, ingest_osm_venues=SUCCESS, ingest_weather=SUCCESS, load_raw=SUCCESS, transform_curated=SUCCESS | True
  no run left hanging in RUNNING for over an hour | 0 | True
  data-quality results persisted | 29 result(s), newest 2026-12-02 09:53 | True

=== 030_model_and_odds.sql ===
  check_name | observed | passed
  facts and dimensions populated | 144 matches, 36 teams, 730 days | True
  model forecast for every match | 0 match(es) without one | True
  no API key in the raw zone | 0 | True
  every fetch is staged | 0 fetch(es) not staged | True
  bookmaker events resolved to fixtures | 18 of 18 | True
  fair probabilities add up per bookmaker quote | 0 | True

=== 040_training_snapshot.sql ===
  check_name | observed | passed
  snapshot partitions written | 1 day(s), 126 row(s) | True
  one row per match and snapshot date | 0 | True
  only matches still to come | 0 | True
  no feature fetched at or after kick-off | 0 | True
  training rows with a label (so far) | 0 of 126 | True

verification: 4/4 queries passed
```

The numbers are the local pipeline's for the same day (144 matches, 288 form
rows, 87 odds rows, 18 of 18 bookmaker events matched), and so are the two
open WARNINGs: after one matchday no club has three matches yet, and a sample
run downloads no crests. The samples' day replays no forecast (`0/0 venue
forecast(s)`: the next matchday is beyond Open-Meteo's 16-day horizon), so
every match states why it has no weather - 118 upcoming ones
`NOT_YET_AVAILABLE`, the 18 already played `NOT_CAPTURED`, 8 whose stadium has
no resolved coordinates `VENUE_UNKNOWN`, the split PostgreSQL gives for the
same day. Five checks are new in the cloud (`snapshot_*`): the training
snapshot has 126 rows, one for each match still to come on 23 September.

## 3. The lake after the run

Production path: source → memory → bucket. Every answer is one object, its
name derived from the question and the day; the envelope carries the
provenance, the payload is stored as received.

```console
$ python -c "..."   # object names under gs://deng-local-lake/raw/
Counter({'osm_venues': 36, 'football_data': 4, 'odds_api': 2})
raw/football_data/ingestion_date=2026-09-23/competitions.CL.json
raw/football_data/ingestion_date=2026-09-23/competitions.CL.matches.json
raw/football_data/ingestion_date=2026-09-23/competitions.CL.standings.json
raw/football_data/ingestion_date=2026-09-23/competitions.CL.teams.json
raw/odds_api/ingestion_date=2026-09-23/soccer_uefa_champs_league~9599ecd057e9~20260921T120000Z.json
raw/odds_api/ingestion_date=2026-09-23/soccer_uefa_champs_league~9599ecd057e9~20260922T080000Z.json
raw/osm_venues/ingestion_date=2026-09-23/team-10.json
...

$ python -c "..."   # the envelope of competitions.CL.matches.json, payload elided
{
  "source": "football-data.org (sample)",
  "endpoint": "competitions/CL/matches",
  "request_params": {},
  "request_url": "file:///home/user/deng/data/sample/football-data/matches_all.json",
  "ingestion_date": "2026-09-23",
  "ingested_at": "2026-09-23T04:00:00.000000Z",
  "run_id": "42b28f0c-6558-4fea-b862-9c06ac1348fb",
  "payload_hash": "1e5a13475e9dda7011c5b2be961b8131e021e61344efe3004db7fbbc8b4672ce",
  "record_count": 144,
  "payload": "{...144 matches, unchanged...}"
}
```

An odds answer is keyed by the request (sport and a hash of its parameters)
*and* the second of the fetch, because every fetch is a new observation of
moving prices; all other answers are keyed by the question alone, so a second
answer to the same question on the same day replaces the first.

## 4. The same day again: a safe rerun

`state.py` (a throwaway script, not part of the repository) prints the number
of objects, a digest over every object name and envelope without `run_id` and
`ingested_at`, and row counts.

```console
$ python state.py   # before
lake: 42 objects under raw/, written by 3 run(s)
      digest of names + envelopes without run_id/ingested_at: 9b2f451c5773
  raw.football_data                    4
  raw.osm_venues                      36
  raw.odds_api                         2
  staging.matches                    144
  curated.fact_match                 144
  curated.fact_team_match_form       288
  curated.fact_match_prediction      144
  curated.fact_bookmaker_odds         87
  curated.fact_match_snapshot        126
  meta.pipeline_runs                  16
  meta.dq_results                     58

$ python -m deng.cloud run --from-samples   # the same day again

=== ingest 2026-09-23 ===
  football-data.org    4 payload(s), 228 records, 0 cached endpoint(s)
      competition          UNCHANGED records=47 hash=ccad28e735b0
      teams                UNCHANGED records=36 hash=fccb2862341b
      standings            UNCHANGED records=1 hash=e60484a8d440
      matches              UNCHANGED records=144 hash=1e5a13475e9d
  openstreetmap.org    0 stadium(s) looked up
  ...
data quality: 27/29 checks passed

cloud run for 2026-09-23: OK

$ python state.py   # after
lake: 42 objects under raw/, written by 3 run(s)
      digest of names + envelopes without run_id/ingested_at: 9b2f451c5773
  raw.football_data                    4
  raw.osm_venues                      36
  raw.odds_api                         2
  staging.matches                    144
  curated.fact_match                 144
  curated.fact_team_match_form       288
  curated.fact_match_prediction      144
  curated.fact_bookmaker_odds         87
  curated.fact_match_snapshot        126
  meta.pipeline_runs                  24
  meta.dq_results                     87
```

**42 objects before, 42 after, the same answers in them; every table the same
size.** What a rerun changes is exactly what it should: each rewritten object
gets the new run's `run_id` (the local loader refreshes its row the same way),
the stadiums are not looked up again because the lake already holds them
(`0 stadium(s) looked up`), and the run log and the check results - histories
by design - gain one row per step and one per check. `test_a_rerun_of_the_same_day_changes_nothing`
asserts the same on every CI run.

## 5. The raw zone rebuilt from the bucket alone

The bucket is the system of record; BigQuery's raw zone is derived from it.

```console
$ python -m deng.cloud load --all
  raw.football_data         4 row(s) loaded
  raw.osm_venues           36 row(s) loaded
  raw.team_crests           0 row(s) loaded
  raw.open_meteo            0 row(s) loaded
  raw.odds_api              2 row(s) loaded
load for every day in the lake: OK

$ python state.py
lake: 42 objects under raw/, written by 3 run(s)
      digest of names + envelopes without run_id/ingested_at: 9b2f451c5773
  raw.football_data                    4
  raw.osm_venues                      36
  raw.odds_api                         2
  ...
```

Each day is loaded into `<table>__landing` and swapped into the day's
partition in one transaction; loading a day twice leaves it as it was.

## 6. Failure behaviour

Without infrastructure the cloud path stops before it touches anything, and
says what to do:

```console
$ GCP_PROJECT_ID= GCS_RAW_BUCKET= python -m deng.cloud run --from-samples
ERROR: GCP_PROJECT_ID and GCS_RAW_BUCKET not set. Create the infrastructure with `make tf-apply` and paste `make tf-output` into .env - or run against the local emulators with `make cloud-emulators` (see README, Google Cloud).
exit code: 1
```

The other cases - a source down, a contract broken, a load or transformation
failing halfway, a CRITICAL check, a run killed mid-step - are C1 to C9 in
[failure-behaviour.md](../failure-behaviour.md), each with the mechanism and
the test that defends it.

## 7. One pipeline, two targets

```console
$ make cloud-emulators && python -m pytest -vv --durations=8   # the whole suite
...
tests/test_cloud_emulator_integration.py::test_init_can_run_again PASSED
tests/test_cloud_emulator_integration.py::test_the_sample_day_runs_from_the_sources_to_curated_bigquery_tables PASSED
tests/test_cloud_emulator_integration.py::test_every_answer_is_in_the_lake_under_the_logical_date PASSED
tests/test_cloud_emulator_integration.py::test_the_checks_ran_and_no_critical_one_failed PASSED
tests/test_cloud_emulator_integration.py::test_the_verification_queries_pass PASSED
tests/test_cloud_emulator_integration.py::test_a_rerun_of_the_same_day_changes_nothing PASSED
tests/test_cloud_emulator_integration.py::test_the_raw_zone_can_be_rebuilt_from_the_bucket_alone PASSED
tests/test_cloud_emulator_integration.py::test_the_dagster_cloud_job_runs_the_same_pipeline PASSED
tests/test_cloud_emulator_integration.py::test_a_hostile_string_survives_the_sql_rendering[x"; DROP TABLE t; --] PASSED
tests/test_cloud_emulator_integration.py::test_a_hostile_string_survives_the_sql_rendering[it's \\ a \\" mix\nwith\tcontrols] PASSED
tests/test_cloud_emulator_integration.py::test_a_hostile_string_survives_the_sql_rendering[Fenerbah\xe7e \u26bd Bod\xf8/Glimt] PASSED
tests/test_cloud_emulator_integration.py::test_the_cloud_warehouse_reproduces_the_local_product PASSED
...
============================= slowest 8 durations ==============================
94.38s call     tests/test_cloud_emulator_integration.py::test_the_dagster_cloud_job_runs_the_same_pipeline
53.94s call     tests/test_cloud_emulator_integration.py::test_a_rerun_of_the_same_day_changes_nothing
27.06s setup    tests/test_cloud_emulator_integration.py::test_the_sample_day_runs_from_the_sources_to_curated_bigquery_tables
20.15s call     tests/test_cloud_emulator_integration.py::test_the_raw_zone_can_be_rebuilt_from_the_bucket_alone
8.79s call     tests/test_cloud_emulator_integration.py::test_the_cloud_warehouse_reproduces_the_local_product
4.62s call     tests/test_cloud_emulator_integration.py::test_the_sample_day_runs_from_the_sources_to_curated_bigquery_tables
...
================= 314 passed, 2 warnings in 313.02s (0:05:13) ==================
```

`test_the_cloud_warehouse_reproduces_the_local_product` runs the same day
through the local pipeline into PostgreSQL and compares, row by row, the
columns that carry the product: `fact_match` (teams, status, outcome),
`fact_team_match_form` (matches considered, points, goals, days since the last
match), `fact_match_weather` (status), `dim_venue` (coordinate status, OSM
reference), `fact_match_prediction` (the model's three probabilities for the
day) and `fact_bookmaker_odds` (prices and fair probabilities per bookmaker).
Identical sets in both warehouses. It found one real difference while the cloud
SQL was written: `days_since_last_match` was one day off for evening kick-offs
(see `TIMESTAMP_DIFF` below).

`test_the_dagster_cloud_job_runs_the_same_pipeline` runs one partition of
`cloud_daily_pipeline` in process, as the schedule would: the four assets
`cloud/lake`, `cloud/raw`, `cloud/curated`, `cloud/dq_results` materialise and
no table changes size.

The images: `docker build --target cloud` and `--target orchestrator` build
(24 s and 36 s here). In the recording sandbox every HTTPS request
leaves through an intercepting proxy, so the base image was swapped for a local
copy that trusts the proxy's certificate (`--build-context`); the repository's
Dockerfile is unchanged.

```console
$ docker run --rm deng-cloud --help
usage: deng.cloud [-h] {init,ingest,load,transform,dq,run,backfill,verify} ...

$ docker run --rm --entrypoint python deng-orchestrator -c "from deng.orchestration.definitions import defs; ..."
orchestrator jobs: ['cloud_daily_pipeline', 'daily_pipeline', 'odds_refresh']
```

## 8. What the emulator proves and what it does not

**Proven on the emulators** (and in CI on every pull request):

* the production path writes straight from memory to the bucket, with the
  object layout of [ADR-007](../adr/ADR-007-cloud-lake-and-warehouse.md);
* BigQuery load jobs from `gs://` URIs, the land-and-swap per day, the rebuild
  of the raw zone from the bucket;
* every transformation file runs, inside its chain's transaction, and gives the
  numbers of the PostgreSQL product;
* reruns and the rebuild change nothing but provenance and history logs;
* the 29 checks and the 4 verification queries run and pass where they should;
* the Dagster job's wiring, partitions and retry policy;
* the rendering of hostile strings into SQL literals.

**Not proven by the emulators** - only a run in a real project can show these:

* **IAM.** The emulators accept anonymous credentials; whether the service
  account's three roles suffice (and nothing more is needed) is untested until
  the runbook's run.
* **Locations.** `europe-west6` is accepted and ignored; a dataset/bucket
  location mismatch would only fail on Google Cloud.
* **Partition pruning and clustering.** The emulator stores tables in SQLite;
  partitions and clusters are accepted but bytes scanned are not measured. The
  runbook records `total_bytes_processed` from `INFORMATION_SCHEMA.JOBS`.
* **Cost and quotas** - no billing, no slot or rate limits, no latency.
* **BigQuery's own strictness.** The SQL is written to what both engines
  accept; a statement the emulator accepts can still fail on BigQuery or the
  other way round. The verification queries are the first thing to run in a
  real project for that reason.
* **Terraform apply** - organisation policies, API enablement taking a few
  minutes to propagate, the bucket name being globally free.

### The emulator gaps that shaped the code

Each found by running the code, each solved in a form that BigQuery accepts too:

| Emulator behaviour | What the code does instead |
|---|---|
| Ignores partition decorators (`table$20260923`) in load jobs | Load into `<table>__landing`, then `DELETE` the day's partition and `INSERT` in one transaction (ADR-007 §3) |
| `MERGE` only from tables, not from a query | `DELETE` + `INSERT` of the slice a file owns (ADR-007 §4) |
| Mishandles `DATE` and `FLOAT64` query parameters | No query parameters: typed literals from one escaping function, tested with hostile strings (ADR-007 §6) |
| A top-level `QUALIFY` in `INSERT ... SELECT` drops rows | `QUALIFY` inside the CTE that needs it |
| `ROUND` on `NUMERIC` returns a string | `CAST(ROUND(CAST(x AS BIGNUMERIC), n) AS NUMERIC)` |
| `STRING_AGG` over no rows crashes the emulator | `ARRAY_TO_STRING(ARRAY(SELECT ...), ', ')` |
| `TIMESTAMP_DIFF(a, b, DAY)` counts calendar-day boundaries; BigQuery counts whole 24-hour intervals | `DIV(TIMESTAMP_DIFF(a, b, SECOND), 86400)` - one meaning on both, and PostgreSQL's (found by the parity test) |
| `FORMAT('%d/%02d', ...)` fails | `CONCAT` + `LPAD` |
| Mis-parses unary minus in some positions (`EXP(-x)`, `-3`) | `EXP(0 - x)`; a negative integer is rendered as `CAST('-3' AS INT64)` |
| `JSON_VALUE` renders JSON integers in exponent form (`1.3972564169e+10`) | `CAST(CAST(... AS FLOAT64) AS INT64)` - exact for the OSM ids, which stay far below 2^53 |
| `create_dataset(exists_ok=True)` answers 500 for an existing dataset | Look the dataset up first; create it only on the emulator, and only if missing - in a project Terraform owns the datasets and `init` fails with a pointer to `make tf-apply` |
| The client libraries retry its 500s for up to ten minutes | Against an emulator no automatic retries, so an error surfaces at once; against BigQuery the default retries stay |
| Its in-memory state degrades after long heavy use (500s, crashes) | Restart: `make cloud-emulators-down && make cloud-emulators`; the tests' skip message says so |

Two rules the SQL follows are BigQuery's own, not the emulator's: a `LEFT
JOIN` needs an equality condition (the forecast's "newest result before this
match" is an inner range join followed by an equality join), and a quote inside
a string literal is escaped with a backslash, not doubled.

## 9. Still to record: the run in the course project

`docs/cloud-runbook.md` takes the same steps in the course's Google Cloud
project - `make tf-apply`, `make cloud-run-samples`, `make cloud-verify`, a live
day, the Dagster job - and lists what to record in
`docs/evidence/cloud-gcp-run.md`: the apply summary, the bucket listing, the
run and verification output, and the bytes scanned per query.
