# Evidence: the cloud pipeline in a real Google Cloud project

Recorded on **4 December 2026** (one Dagster run on 6 December, see
[5](#a-second-run-on-6-december)) by following the [cloud runbook](../cloud-runbook.md)
step by step. Every block below is verbatim console output; the pipeline's own
`INFO` log lines (timestamped) are left out, and so are shell prompts and home
directory paths - nothing else. No keys or tokens appear anywhere.

| | |
|---|---|
| Project | `deng-football-predictions`, billing enabled (BigQuery sandbox off) |
| Region | `europe-west6` (Zurich) - bucket and all four datasets |
| Where the commands ran | Google Cloud Shell: Python 3.12.3, Docker 29.9.3, Terraform 1.17.3 (installed into `~/bin`, see [8](#8-what-failed-and-what-fixed-it)) |
| Identity of the pipeline | the service account `deng-pipeline@deng-football-predictions.iam.gserviceaccount.com`, by impersonation - no key file |
| Code | steps 1-3 at `a79f33b` (`main`); every run from 11:38 on - the end of the live run, the Dagster run, the reruns - at `6972bcf`. The commits after it (`cbfbd97`, `d93a122`) change only the Makefile and the runbook |

| Runbook step | Result | Section |
|---|---|---|
| 1. Terraform | `Apply complete! Resources: 17 added` | [1](#1-infrastructure-terraform) |
| 2. Impersonation | works; one Cloud Shell setting had to go first | [2](#2-the-pipeline-runs-as-its-service-account) |
| 3. The samples' day | `27/29` checks, `cloud run for 2026-09-23: OK`, `4/4` queries | [3](#3-the-samples-day-make-cloud-run-samples) |
| 4. A live day, eight leagues | `27/29` checks (all CRITICAL pass), `4/4` queries - after two fixes to how the code talks to Cloud Storage | [4](#4-a-live-day-make-cloud-run) |
| 5. Dagster | schedule `RUNNING`, run for 2026-12-04 `SUCCESS`, `4/4` queries; a second run for 2026-12-06 `SUCCESS` (6 Dec) | [5](#5-orchestrated-dagster) |
| 6. The claims as queries | safe rerun, the training set, the run log, partition pruning | [6](#6-the-claims-as-queries) |

## 1. Infrastructure: Terraform

`make tf-plan` ended with `Plan: 17 to add, 0 to change, 0 to destroy.`

```console
$ make tf-apply
...
Apply complete! Resources: 17 added, 0 changed, 0 destroyed.

Outputs:

bucket_name = "deng-football-predictions-deng-lake"
bucket_url = "gs://deng-football-predictions-deng-lake"
datasets = {
  "curated" = "cl_intelligence_curated"
  "meta" = "cl_intelligence_meta"
  "raw" = "cl_intelligence_raw"
  "staging" = "cl_intelligence_staging"
}
env = <<EOT
GCP_PROJECT_ID=deng-football-predictions
GCP_REGION=europe-west6
GCS_RAW_BUCKET=deng-football-predictions-deng-lake
BIGQUERY_DATASET_PREFIX=cl_intelligence

EOT
impersonation_command = "gcloud auth application-default login --impersonate-service-account=deng-pipeline@deng-football-predictions.iam.gserviceaccount.com"
service_account_email = "deng-pipeline@deng-football-predictions.iam.gserviceaccount.com"
```

The `env` block went into `.env` unchanged
(`terraform -chdir=terraform output -raw env >> .env`).

## 2. The pipeline runs as its service account

```console
$ gcloud auth application-default login \
    --impersonate-service-account=deng-pipeline@deng-football-predictions.iam.gserviceaccount.com
```

The first sample run then failed on its first Cloud Storage request - not on a
missing storage role, but on a quota project:

```text
google.api_core.exceptions.Forbidden: 403 GET https://storage.googleapis.com/storage/v1/b/deng-football-predictions-deng-lake/o/raw%2Ffootball_data%2Fingestion_date%3D2026-09-23%2Fcompetitions.CL.json?projection=noAcl&prettyPrint=false: deng-pipeline@deng-football-predictions.iam.gserviceaccount.com does not have serviceusage.services.use access to the Google Cloud project.
```

Cloud Shell sets `GOOGLE_CLOUD_QUOTA_PROJECT` in every session, and the client
libraries then name that project as the quota project of every request:

```console
$ env | grep -i quota
GOOGLE_CLOUD_QUOTA_PROJECT=deng-football-predictions
$ .venv/bin/python -c "import google.auth; print('quota project:', google.auth.default()[0].quota_project_id)"
quota project: deng-football-predictions
$ unset GOOGLE_CLOUD_QUOTA_PROJECT
$ .venv/bin/python -c "import google.auth; print('quota project:', google.auth.default()[0].quota_project_id)"
quota project: None
```

With the variable unset, the three roles Terraform grants were enough for every
step of every run below. **IAM, proven:** `storage.objectUser` on the bucket,
`bigquery.dataEditor` on the four datasets, `bigquery.jobUser` on the project -
nothing more was needed.

## 3. The samples' day: `make cloud-run-samples`

```console
$ make cloud-run-samples
FOOTBALL_DATA_COMPETITIONS=CL .venv/bin/python -m deng.cloud init
applied 5 BigQuery SQL file(s): 010_raw_tables.sql, 020_meta_tables.sql, 030_staging_tables.sql, 040_curated_tables.sql, 050_views.sql
FOOTBALL_DATA_COMPETITIONS=CL .venv/bin/python -m deng.cloud run --from-samples

=== ingest 2026-09-23 ===
  football-data.org    4 payload(s), 228 records, 0 cached endpoint(s)
      competition          INSERTED  records=47 hash=ccad28e735b0
      teams                INSERTED  records=36 hash=fccb2862341b
      standings            INSERTED  records=1 hash=e60484a8d440
      matches              INSERTED  records=144 hash=1e5a13475e9d
  openstreetmap.org    36 stadium(s) looked up
  club crests          skipped: a sample run downloads nothing
  open-meteo.com       0/0 venue forecast(s) stored
  the-odds-api.com     soccer_uefa_champs_league: 2 sample fetch(es) stored; soccer_epl: 0 sample fetch(es) stored; soccer_germany_bundesliga: 0 sample fetch(es) stored; soccer_spain_la_liga: 0 sample fetch(es) stored; soccer_italy_serie_a: 0 sample fetch(es) stored; soccer_france_ligue_one: 0 sample fetch(es) stored; soccer_netherlands_eredivisie: 0 sample fetch(es) stored; soccer_portugal_primeira_liga: 0 sample fetch(es) stored
ingest to gs://deng-football-predictions-deng-lake/raw/ for 2026-09-23: OK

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
```

The same two open WARNINGs as locally and on the emulators: the form window
(early in a season) and the crests (a sample run downloads none).

```console
$ make cloud-verify
.venv/bin/python -m deng.cloud verify

=== 010_lake_and_raw.sql ===
  check_name | observed | passed
  no duplicate business keys | 0 | True
  raw payloads present | 4 | True
  four current endpoints per competition | 1 complete competition/source group(s) | True
  every raw row belongs to a known run | 0 | True
  lake objects behind the raw zone | gs://deng-football-predictions-deng-lake/raw/ - 1 ingestion day(s) | True
  match payload carries matches | 144 | True

=== 020_run_log.sql ===
  check_name | observed | passed
  no run left hanging in RUNNING for over an hour | 0 | True
  data-quality results persisted | 29 result(s), newest 2026-12-04 08:39 | True
  at least one run recorded | 10 | True
  newest run of every step succeeded | data_quality=SUCCESS, fetch_crests=SUCCESS, ingest_football_raw=SUCCESS, ingest_odds=SUCCESS, ingest_osm_venues=SUCCESS, ingest_weather=SUCCESS, load_raw=SUCCESS, transform_curated=SUCCESS | True

=== 030_model_and_odds.sql ===
  check_name | observed | passed
  bookmaker events resolved to fixtures | 18 of 18 | True
  no API key in the raw zone | 0 | True
  every fetch is staged | 0 fetch(es) not staged | True
  fair probabilities add up per bookmaker quote | 0 | True
  model forecast for every match | 0 match(es) without one | True
  facts and dimensions populated | 144 matches, 36 teams, 730 days | True

=== 040_training_snapshot.sql ===
  check_name | observed | passed
  snapshot partitions written | 1 day(s), 126 row(s) | True
  one row per match and snapshot date | 0 | True
  only matches still to come | 0 | True
  no feature fetched at or after kick-off | 0 | True
  training rows with a label (so far) | 0 of 126 | True

verification: 4/4 queries passed
```

**BigQuery's own strictness, proven:** every schema, transformation, check and
verification file written against the emulator ran unchanged on BigQuery.

## 4. A live day: `make cloud-run`

With `FOOTBALL_DATA_API_KEY` set and the eight competitions of `.env`
(`CL,PL,BL1,PD,SA,FL1,DED,PPL`); `ODDS_API_KEY` stayed empty, so the odds step
skips the live fetch by design. The football-data.org ingest took 9.5 minutes
(free tier: 10 requests a minute) and succeeded. Every later step that reads the
lake back then failed in Cloud Shell - the full story is in
[8](#8-what-failed-and-what-fixed-it). The steps were resumed one at a time
(`python -m deng.cloud ingest --only <source>`, then `load`, `transform`, `dq`);
the outputs of the successful attempts, each with the code it ran on. The first
two ran through `/tmp/fresh_reads.py`, a wrapper outside the repository that
closed the pooled connection before each download and then called the same
CLI ([8](#the-cloud-storage-stalls), attempt 1):

```console
$ .venv/bin/python /tmp/fresh_reads.py ingest --only openstreetmap     # a79f33b + wrapper
  openstreetmap.org    167 stadium(s) looked up
ingest to gs://deng-football-predictions-deng-lake/raw/ for 2026-12-04: OK
$ .venv/bin/python /tmp/fresh_reads.py ingest --only crests            # a79f33b + wrapper
  club crests          203 fetched, 0 failed
ingest to gs://deng-football-predictions-deng-lake/raw/ for 2026-12-04: OK
$ .venv/bin/python -m deng.cloud ingest --only weather                 # 36556b2
  open-meteo.com       113/113 venue forecast(s) stored
ingest to gs://deng-football-predictions-deng-lake/raw/ for 2026-12-04: OK
$ .venv/bin/python -m deng.cloud ingest --only odds                    # 6972bcf, as are load, transform, dq
  the-odds-api.com     soccer_uefa_champs_league: skipped: ODDS_API_KEY is not set; soccer_epl: skipped: ODDS_API_KEY is not set; soccer_germany_bundesliga: skipped: ODDS_API_KEY is not set; soccer_spain_la_liga: skipped: ODDS_API_KEY is not set; soccer_italy_serie_a: skipped: ODDS_API_KEY is not set; soccer_france_ligue_one: skipped: ODDS_API_KEY is not set; soccer_netherlands_eredivisie: skipped: ODDS_API_KEY is not set; soccer_portugal_primeira_liga: skipped: ODDS_API_KEY is not set
ingest to gs://deng-football-predictions-deng-lake/raw/ for 2026-12-04: OK
$ .venv/bin/python -m deng.cloud load
  raw.football_data        80 row(s) loaded
  raw.osm_venues          167 row(s) loaded
  raw.team_crests         203 row(s) loaded
  raw.open_meteo          113 row(s) loaded
  raw.odds_api              0 row(s) loaded
load for 2026-12-04: OK
$ .venv/bin/python -m deng.cloud transform
  staging.matches                    10103 rows
  staging.teams                        203 rows
  staging.standings                    204 rows
  staging.venues                       203 rows
  staging.weather_forecast           10656 rows
  staging.bookmaker_odds               428 rows
  staging.odds_event_match              18 rows
  curated.dim_team                     203 rows
  curated.dim_venue                    203 rows
  curated.dim_date                    1826 rows
  curated.fact_match                 10103 rows
  curated.fact_team_match_form       20206 rows
  curated.fact_match_weather         10103 rows
  curated.fact_match_prediction      10247 rows
  curated.fact_bookmaker_odds           87 rows
  curated.fact_match_snapshot         1703 rows
  bookmaker events matched: 18, unmatched: 0
transform for 2026-12-04: OK
$ .venv/bin/python -m deng.cloud dq
  [PASS] fact_match_not_empty                 CRITICAL 10103
  [PASS] match_id_unique                      CRITICAL 0
  [PASS] no_match_lost_in_transformation      CRITICAL 10103 staged / 10103 curated
  [PASS] teams_differ                         CRITICAL 0
  [PASS] finished_matches_have_an_outcome     CRITICAL 0
  [PASS] outcome_matches_the_goals            CRITICAL 0
  [PASS] goals_are_plausible                  WARNING  0
  [PASS] every_match_has_two_form_rows        CRITICAL 0
  [PASS] form_counts_add_up                   CRITICAL 0
  [PASS] form_uses_no_future_matches          CRITICAL 0
  [PASS] form_window_is_well_populated        WARNING  97% with >= 3 matches
  [PASS] dim_team_complete                    CRITICAL 0
  [PASS] every_match_has_a_weather_row        CRITICAL 0
  [PASS] weather_fetched_before_kickoff       CRITICAL 0
  [PASS] weather_values_plausible             CRITICAL 0
  [FAIL] no_forecast_missing_inside_horizon   WARNING  9 match(es) MISSING
  [PASS] every_team_has_a_venue_row           WARNING  0 team(s) without a venue row
  [PASS] prediction_for_every_match           CRITICAL 0 match(es) without a forecast
  [PASS] prediction_probabilities_sum_to_one  CRITICAL 0
  [PASS] odds_fair_probabilities_sum_to_one   CRITICAL 0
  [PASS] odds_prices_plausible                WARNING  0
  [PASS] odds_events_resolved_to_fixtures     WARNING   (0 unmatched)
  [FAIL] odds_fresh_before_kickoff            WARNING  newest fetch 2026-09-22 08:00
  [PASS] every_team_has_a_crest               WARNING  0 team(s) without a crest
  [PASS] snapshot_one_row_per_match_and_day   CRITICAL 0
  [PASS] snapshot_only_upcoming_matches       CRITICAL 0
  [PASS] snapshot_form_known_on_snapshot_day  CRITICAL 0
  [PASS] snapshot_features_before_kickoff     CRITICAL 0
  [PASS] snapshot_written_for_the_day         WARNING  1577 snapshot row(s) for 2026-12-04, 1577 upcoming match(es)

data quality: 27/29 checks passed
```

With past seasons and crests ingested, the two WARNINGs of the samples' day pass
(form window 97 %, every team has a crest). Two others are open, both explained
by the inputs: 9 matches inside the forecast horizon have no weather row - their
home stadium is one OpenStreetMap does not know (`NOT_AVAILABLE` in the
stadium lookup, `VENUE_UNKNOWN` in the snapshot below) - and the newest odds are
the September sample, as no odds key was set.

```console
$ make cloud-verify
.venv/bin/python -m deng.cloud verify

=== 010_lake_and_raw.sql ===
  check_name | observed | passed
  raw payloads present | 84 | True
  lake objects behind the raw zone | gs://deng-football-predictions-deng-lake/raw/ - 2 ingestion day(s) | True
  every raw row belongs to a known run | 0 | True
  match payload carries matches | 380 | True
  no duplicate business keys | 0 | True
  four current endpoints per competition | 8 complete competition/source group(s) | True

=== 020_run_log.sql ===
  check_name | observed | passed
  no run left hanging in RUNNING for over an hour | 0 | True
  data-quality results persisted | 58 result(s), newest 2026-12-04 11:53 | True
  at least one run recorded | 25 | True
  newest run of every step succeeded | data_quality=SUCCESS, fetch_crests=SUCCESS, ingest_football_raw=SUCCESS, ingest_odds=SUCCESS, ingest_osm_venues=SUCCESS, ingest_weather=SUCCESS, load_raw=SUCCESS, transform_curated=SUCCESS | True

=== 030_model_and_odds.sql ===
  check_name | observed | passed
  every fetch is staged | 0 fetch(es) not staged | True
  bookmaker events resolved to fixtures | 18 of 18 | True
  fair probabilities add up per bookmaker quote | 0 | True
  no API key in the raw zone | 0 | True
  facts and dimensions populated | 10103 matches, 203 teams, 1826 days | True
  model forecast for every match | 0 match(es) without one | True

=== 040_training_snapshot.sql ===
  check_name | observed | passed
  snapshot partitions written | 2 day(s), 1703 row(s) | True
  one row per match and snapshot date | 0 | True
  only matches still to come | 0 | True
  no feature fetched at or after kick-off | 0 | True
  training rows with a label (so far) | 72 of 1703 | True

verification: 4/4 queries passed
```

## 5. Orchestrated: Dagster

`GCLOUD_CONFIG_DIR` pointed at Cloud Shell's gcloud folder (under `/tmp`, see
the runbook's step 5), then `make orchestrator` built `deng-orchestrator:local`
from `6972bcf` and started PostgreSQL, the webserver and the daemon. The
containers see the impersonation login, without a quota project:

```console
$ docker exec deng-dagster-daemon python -c "import google.auth; c, p = google.auth.default(); print(type(c).__name__, '| quota project:', c.quota_project_id)"
Credentials | quota project: None
$ docker compose exec dagster-webserver dagster schedule list --running -w /opt/dagster/dagster_home/workspace.yaml
Repository __repository__
*************************
Schedule: cloud_daily_pipeline_schedule [RUNNING]
Cron Schedule: 30 6 * * *
*******************************************
Schedule: daily_pipeline_schedule [RUNNING]
Cron Schedule: 0 6 * * *
*****************************************
Schedule: odds_refresh_schedule [RUNNING]
Cron Schedule: 0 0 * * *
$ docker compose exec dagster-webserver dagster job backfill -j cloud_daily_pipeline --partitions 2026-12-04 -w /opt/dagster/dagster_home/workspace.yaml --noprompt

 Job: cloud_daily_pipeline
   Partitions: 
                 2026-12-04

Launching runs... 
Launched backfill job `kcjhspki`
```

(The two commands are what `make dagster-status` and `make dagster-cloud-run`
run, added to the Makefile during this recording; the code server's own log
lines are left out.) Fifteen minutes later:

```console
$ docker compose exec dagster-webserver python -c "from dagster import DagsterInstance as I; [print(r.run_id[:8], r.job_name, r.tags.get('dagster/partition', '-'), r.status.value) for r in I.get().get_runs(limit=5)]"
a5100a29 cloud_daily_pipeline 2026-12-04 SUCCESS
```

The run log in BigQuery holds its eight steps, 13:14 to 13:29 (the first eight
rows of the run log in [6](#6-the-claims-as-queries)); `make cloud-verify`
afterwards: `verification: 4/4 queries passed`, `at least one run recorded | 33`,
`data-quality results persisted | 87 result(s), newest 2026-12-04 13:29`.

### A second run, on 6 December

Run `a5100a29` cannot be shown in the Dagster UI any more: Dagster keeps its run
history in PostgreSQL on a Docker volume, and Cloud Shell keeps only the home
folder between sessions - Docker's volumes went with the session. For the
screenshot in [7](#7-screenshots), today's partition ran in a new session, at
`d93a122` (same `src/` as `6972bcf`), after the impersonation login and
`GCLOUD_CONFIG_DIR` were set again:

```console
$ make dagster-cloud-run
docker compose exec dagster-webserver dagster job backfill -j cloud_daily_pipeline         --partitions $(TZ=Europe/Zurich date +%F)         -w /opt/dagster/dagster_home/workspace.yaml --noprompt

 Job: cloud_daily_pipeline
   Partitions: 
                 2026-12-06

Launching runs... 
Launched backfill job `qhkijitu`
$ make dagster-status
(the schedule list, as above)
ddd87ac4 cloud_daily_pipeline 2026-12-06 STARTED
```

Run `ddd87ac4` (backfill `qhkijitu`) started 08:40:35 Zurich time and finished
in 14 min 42 s with `RUN_SUCCESS`: four steps succeeded, none errored.
`cloud_lake`, the step that calls the APIs and writes the lake, took about 11.5
of the 14.7 minutes.
Partition 2026-12-06 is a new day: the data recorded for 2026-12-04 above was
not touched.

## 6. The claims as queries

The runbook's queries, run with
`bq query --use_legacy_sql=false --location=europe-west6 --max_rows=30`.

### Safe rerun

```text
before `make cloud-run-samples`      after it                    after it, a second time
+------------+-------+               +------------+-------+      +------------+-------+
|    zone    |   n   |               |    zone    |   n   |      |    zone    |   n   |
+------------+-------+               +------------+-------+      +------------+-------+
| raw        |    84 |               | raw        |    84 |      | raw        |    84 |
| snapshot   |  1703 |               | snapshot   |  1703 |      | snapshot   |  1703 |
| prediction | 10247 |               | prediction | 20206 |      | prediction | 20206 |
+------------+-------+               +------------+-------+      +------------+-------+
```

Raw and snapshot stay put. `prediction` grows on the first rerun, and that is
not a duplicate: `fact_match_prediction` is a history table, one forecast day
per `as_of_date`, and a run replaces only its own day (`DELETE ... WHERE
as_of_date = <day>`, then `INSERT`). The rerun rebuilt 2026-09-23 - which the
first sample run had computed over the 144 Champions League matches then in
`fact_match` - over the 10,103 matches of eight leagues that the live day had
loaded since. The input had changed, not the rerun. Per day, every match once:

```text
+------------+-----------+---------+
| as_of_date | row_count | matches |
+------------+-----------+---------+
| 2026-09-23 |     10103 |   10103 |
| 2026-12-04 |     10103 |   10103 |
+------------+-----------+---------+
```

and the second rerun, with the input unchanged, changes nothing:

```console
$ diff after_counts.txt after2_counts.txt && echo "counts identical"
counts identical
```

The same mix of a replayed September day and a live December day explains the
one WARNING of those reruns, `snapshot_written_for_the_day: 126 snapshot row(s)
for 2026-09-23, 1577 upcoming match(es)` (`data quality: 28/29`): the check
compares the replayed day's snapshot with today's upcoming matches.

### The training set a week before kick-off

The first rows of 30 (`--max_rows=30`):

```text
+---------------+----------+-----------------+------------------+------------------+----------------+------------------+-----------------+---------------------+
| snapshot_date | match_id | days_to_kickoff | home_form_points | away_form_points | weather_status | market_prob_home | label_available | label_outcome_90min |
+---------------+----------+-----------------+------------------+------------------+----------------+------------------+-----------------+---------------------+
|    2026-12-04 |   558490 |               8 |               12 |               11 | AVAILABLE      |             NULL |           false | NULL                |
|    2026-12-04 |   558491 |               7 |                5 |                9 | AVAILABLE      |             NULL |           false | NULL                |
|    2026-12-04 |   558492 |               8 |                1 |                1 | VENUE_UNKNOWN  |             NULL |           false | NULL                |
|    2026-12-04 |   558494 |               8 |                3 |                4 | AVAILABLE      |             NULL |           false | NULL                |
|    2026-12-04 |   558802 |               8 |                9 |                6 | AVAILABLE      |             NULL |           false | NULL                |
|    2026-12-04 |   558804 |               8 |                4 |                8 | AVAILABLE      |             NULL |           false | NULL                |
```

Form points as known on the snapshot day, the weather status, no market
probability (no odds key) and no label yet - these matches are still to be
played. The query returned the same rows before and after the reruns.

### The run log

Before the reruns, the 20 newest runs - the Dagster run at the top, and below it
the live day's failed attempts with the error each one recorded:

```text
+---------------------+--------------+---------+---------------------+---------------------+---------------------------------------------------------------------------------------------------------------------------------------+
|    pipeline_name    | logical_date | status  |     started_at      |     finished_at     |                                                             error_message                                                             |
+---------------------+--------------+---------+---------------------+---------------------+---------------------------------------------------------------------------------------------------------------------------------------+
| data_quality        |   2026-12-04 | SUCCESS | 2026-12-04 13:29:02 | 2026-12-04 13:29:18 | NULL                                                                                                                                  |
| transform_curated   |   2026-12-04 | SUCCESS | 2026-12-04 13:27:56 | 2026-12-04 13:28:56 | NULL                                                                                                                                  |
| load_raw            |   2026-12-04 | SUCCESS | 2026-12-04 13:26:57 | 2026-12-04 13:27:50 | NULL                                                                                                                                  |
| ingest_odds         |   2026-12-04 | SUCCESS | 2026-12-04 13:21:57 | 2026-12-04 13:26:43 | NULL                                                                                                                                  |
| ingest_weather      |   2026-12-04 | SUCCESS | 2026-12-04 13:20:34 | 2026-12-04 13:21:56 | NULL                                                                                                                                  |
| fetch_crests        |   2026-12-04 | SUCCESS | 2026-12-04 13:19:39 | 2026-12-04 13:20:33 | NULL                                                                                                                                  |
| ingest_osm_venues   |   2026-12-04 | SUCCESS | 2026-12-04 13:18:34 | 2026-12-04 13:19:38 | NULL                                                                                                                                  |
| ingest_football_raw |   2026-12-04 | SUCCESS | 2026-12-04 13:14:41 | 2026-12-04 13:18:33 | NULL                                                                                                                                  |
| data_quality        |   2026-12-04 | SUCCESS | 2026-12-04 11:53:35 | 2026-12-04 11:53:50 | NULL                                                                                                                                  |
| transform_curated   |   2026-12-04 | SUCCESS | 2026-12-04 11:52:35 | 2026-12-04 11:53:31 | NULL                                                                                                                                  |
| load_raw            |   2026-12-04 | SUCCESS | 2026-12-04 11:51:43 | 2026-12-04 11:52:31 | NULL                                                                                                                                  |
| ingest_odds         |   2026-12-04 | SUCCESS | 2026-12-04 11:38:03 | 2026-12-04 11:51:39 | NULL                                                                                                                                  |
| ingest_odds         |   2026-12-04 | FAILED  | 2026-12-04 11:37:00 | 2026-12-04 11:37:11 | KeyboardInterrupt:                                                                                                                    |
| ingest_odds         |   2026-12-04 | FAILED  | 2026-12-04 11:35:37 | 2026-12-04 11:36:19 | KeyboardInterrupt:                                                                                                                    |
| ingest_odds         |   2026-12-04 | FAILED  | 2026-12-04 11:24:49 | 2026-12-04 11:31:48 | RetryError: Timeout of 120.0s exceeded, last exception: HTTPSConnectionPool(host='storage.googleapis.com', port=443): Read timed out. |
| ingest_weather      |   2026-12-04 | SUCCESS | 2026-12-04 11:22:53 | 2026-12-04 11:24:45 | NULL                                                                                                                                  |
| ingest_weather      |   2026-12-04 | FAILED  | 2026-12-04 11:07:46 | 2026-12-04 11:14:00 | RetryError: Timeout of 120.0s exceeded, last exception: HTTPSConnectionPool(host='storage.googleapis.com', port=443): Read timed out. |
| ingest_weather      |   2026-12-04 | FAILED  | 2026-12-04 10:41:29 | 2026-12-04 10:45:13 | RetryError: Timeout of 120.0s exceeded, last exception: HTTPSConnectionPool(host='storage.googleapis.com', port=443): Read timed out. |
| fetch_crests        |   2026-12-04 | SUCCESS | 2026-12-04 10:39:14 | 2026-12-04 10:41:26 | NULL                                                                                                                                  |
| ingest_osm_venues   |   2026-12-04 | SUCCESS | 2026-12-04 10:34:34 | 2026-12-04 10:39:11 | NULL                                                                                                                                  |
+---------------------+--------------+---------+---------------------+---------------------+---------------------------------------------------------------------------------------------------------------------------------------+
```

After the reruns the eight runs of `2026-09-23`, 13:43 to 13:45, all `SUCCESS`,
sit on top. The two `KeyboardInterrupt` rows are attempts stopped by hand: even
an interrupted run is recorded as `FAILED` with its reason, none is left
`RUNNING` (`no run left hanging in RUNNING for over an hour | 0`).

### Partition pruning

`fact_match_snapshot` is partitioned by `snapshot_date` and clustered by
`days_to_kickoff, match_id`. The same column read for one day and for all days,
as a dry run (nothing billed):

```console
$ bq query --use_legacy_sql=false --location=europe-west6 --dry_run \
    'SELECT SUM(days_to_kickoff) FROM cl_intelligence_curated.fact_match_snapshot WHERE snapshot_date = "2026-09-23"'
Query successfully validated. Assuming the tables are not modified, running this query will process upper bound of 2016 bytes of data.
$ bq query --use_legacy_sql=false --location=europe-west6 --dry_run \
    'SELECT SUM(days_to_kickoff) FROM cl_intelligence_curated.fact_match_snapshot'
Query successfully validated. Assuming the tables are not modified, running this query will process upper bound of 13624 bytes of data.
```

The arithmetic shows what was read. One day: the 126 rows of the 2026-09-23
partition, 8 bytes of `days_to_kickoff` plus 8 of the filter column
`snapshot_date` each - 126 x 16 = 2016. All days: the 1703 rows of both
partitions, `days_to_kickoff` only - 1703 x 8 = 13624. The filtered query
touches only its own partition; the other day's 1577 rows are never read.
With two days the saving is about a factor of 7 here; it grows with every day
the table keeps.

A first attempt with `SELECT COUNT(*)` reported 1008 bytes for one day and
**0 bytes** for the whole table - BigQuery answers an unfiltered `COUNT(*)` from
the table's metadata, so that pair compares two different things. The runbook
now reads a real column in both queries.

## 7. Screenshots

### The data lake: `raw/football_data/ingestion_date=2026-12-04/`

The bucket in `europe-west6`, not public, with soft delete and object
versioning. Next to `football_data/` sit the other sources' folders (`odds_api/`,
`open_meteo/`, `osm_venues/`, `team_crest_images/`, `team_crests/`), and next to
2026-12-04 the samples' day 2026-09-23. The console shows Zurich time (UTC+1);
the run log of [6](#the-run-log) is in UTC. The `~season=` files, created at
10:13 (09:13 UTC), come from the football ingest of `make cloud-run` ([4](#4-a-live-day-make-cloud-run)) and
were not written again. The current competition files, created at 14:18
(13:18 UTC), were rewritten under the same names by the Dagster run's
`ingest_football_raw` (13:14-13:18 UTC).

![The bucket's raw/football_data folder for 2026-12-04](cloud-gcp-bucket.png)

### Partitioning and clustering: `fact_match_snapshot`, *Details* tab

Partitioned by `DAY` on `snapshot_date`, partitions never expire, clustered by
`days_to_kickoff, match_id` - as `sql/bigquery/schema/040_curated_tables.sql`
declares it, and what the dry runs of [6](#partition-pruning) measured. *Partition filter:
Not required*, so a query without a date filter still runs (and reads every
day). Created 09:29 UTC+1 (08:29 UTC) by the samples' day of
[3](#3-the-samples-day-make-cloud-run-samples); last modified 14:50 UTC+1 (13:50 UTC),
during the reruns of [6](#safe-rerun).

![fact_match_snapshot, Details tab: partitioned by snapshot_date, clustered by days_to_kickoff and match_id](cloud-gcp-partitioning.png)

### The Dagster run of `cloud_daily_pipeline`

Run `ddd87ac4` of [the second run](#a-second-run-on-6-december), partition
2026-12-06: `Success`, four assets, 14:42. The timeline shows the four steps in
order - `cloud_lake`, `cloud_raw`, `cloud_curated`, `cloud_dq_results` -
*Errored (0)*, *Succeeded (4)*; the event log ends with
`ASSET_MATERIALIZATION` of `cloud / dq_results` for 2026-12-06 and
`RUN_SUCCESS`. (The run of 4 December, `a5100a29`, was lost with its Cloud
Shell session; its `SUCCESS` is recorded in [5](#5-orchestrated-dagster).)

![Dagster run ddd87ac4 of cloud_daily_pipeline, partition 2026-12-06: Success, four steps succeeded](cloud-gcp-dagster-run.png)

## 8. What failed, and what fixed it

In the order they happened. Three needed a change to the repository; the rest
are Cloud Shell's and are now in the runbook's troubleshooting table.

| What happened | Cause | Fix |
|---|---|---|
| `terraform: command not found` | Cloud Shell no longer ships Terraform | the release binary from releases.hashicorp.com into `~/bin` (survives sessions) |
| `gcloud auth application-default login` asked to enable `cloudresourcemanager.googleapis.com` | a fresh project | answered `y`; Terraform enables the four APIs the pipeline needs itself |
| `403 ... does not have serviceusage.services.use` on the first Cloud Storage request | Cloud Shell sets `GOOGLE_CLOUD_QUOTA_PROJECT`; the service account may not bill a quota project | `unset GOOGLE_CLOUD_QUOTA_PROJECT` ([2](#2-the-pipeline-runs-as-its-service-account)) |
| Live day: `ingest_osm_venues` failed twice with `storage.googleapis.com ... Read timed out`, `RetryError: Timeout of 120.0s exceeded` | see below | see below |
| After a new Cloud Shell session the containers had no credentials | Cloud Shell keeps the gcloud folder under `/tmp`, which a new session empties and renames | step 2's login again, `GCLOUD_CONFIG_DIR` set from `gcloud info` (now the runbook's step 5) |
| `dagster run list` printed no status | Dagster 1.13's CLI lists id and job only | `make dagster-status` reads the runs from the instance (`d93a122`) |
| The runbook's pruning pair showed the full scan cheaper than one day | `COUNT(*)` without a filter is answered from metadata | the runbook reads a real column ([6](#partition-pruning)) |
| Two days later the Dagster UI showed *No runs found* | Dagster's run history is in PostgreSQL on a Docker volume, and Cloud Shell keeps only the home folder between sessions | a second run for 2026-12-06 for the screenshot ([5](#a-second-run-on-6-december)); for a lasting history, run the orchestrator on a laptop or VM |

### The Cloud Storage stalls

The football ingest wrote 80 answers to the bucket without trouble; reading them
back failed. Downloading the 32 `teams` answers one after another on the
client's one reused connection (the library default), with 30 s per read and no
retry:

```text
  2.2s  size=32978  enc=None  OK 32978 bytes  raw/football_data/ingestion_date=2026-09-23/competitions.CL.teams.json
 74.9s  size=73930  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.BL1.teams.json
  0.6s  size=77203  enc=None  OK 77203 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.BL1.teams~season=2023.json
  1.6s  size=80999  enc=None  OK 80999 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.BL1.teams~season=2024.json
  6.4s  size=78716  enc=None  OK 78716 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.BL1.teams~season=2025.json
 63.2s  size=140565  enc=None  OK 140565 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.CL.teams.json
 54.6s  size=149025  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.CL.teams~season=2023.json
  1.4s  size=174619  enc=None  OK 174619 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.CL.teams~season=2024.json
 56.7s  size=172850  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.CL.teams~season=2025.json
  0.9s  size=69778  enc=None  OK 69778 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.DED.teams.json
  3.9s  size=78404  enc=None  OK 78404 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.DED.teams~season=2023.json
 62.3s  size=80013  enc=None  OK 80013 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.DED.teams~season=2024.json
 89.9s  size=82129  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.DED.teams~season=2025.json
  0.4s  size=68602  enc=None  OK 68602 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.FL1.teams.json
  2.4s  size=78559  enc=None  OK 78559 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.FL1.teams~season=2023.json
 20.6s  size=79180  enc=None  OK 79180 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.FL1.teams~season=2024.json
 38.7s  size=81370  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.FL1.teams~season=2025.json
  0.8s  size=75678  enc=None  OK 75678 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.PD.teams.json
  2.8s  size=93705  enc=None  OK 93705 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.PD.teams~season=2023.json
 22.0s  size=93293  enc=None  OK 93293 bytes  raw/football_data/ingestion_date=2026-12-04/competitions.PD.teams~season=2024.json
 42.3s  size=95792  enc=None  FAIL ConnectionError  raw/football_data/ingestion_date=2026-12-04/competitions.PD.teams~season=2025.json
```

(the remaining three leagues the same.) After each failure the connection is
new and fast, then every download is slower than the one before - 0.4 s,
2.4 s, 20.6 s, failure - for 70-175 KB objects. The same 32 objects with a new
client, so a new connection, for each:

```text
  1.6s  OK 73930  competitions.BL1.teams.json
  1.2s  OK 77203  competitions.BL1.teams~season=2023.json
  1.9s  OK 80999  competitions.BL1.teams~season=2024.json
  1.6s  OK 78716  competitions.BL1.teams~season=2025.json
  0.8s  OK 140565  competitions.CL.teams.json
  1.8s  OK 149025  competitions.CL.teams~season=2023.json
  2.6s  OK 174619  competitions.CL.teams~season=2024.json
  3.8s  OK 172850  competitions.CL.teams~season=2025.json
```

(32 of 32 under 4 s; `storage.googleapis.com` resolved to IPv4.) The samples'
day had passed because it makes a few dozen requests; a live day of eight
leagues makes hundreds. What makes Cloud Shell's connections degrade was not
found - it is outside this repository.

What happened next, and what each attempt changed:

1. A wrapper outside the repository closed the pooled connection before each
   download: `ingest_osm_venues` (167 stadiums) and `fetch_crests` (203 crests)
   passed; `ingest_weather` then failed on a *listing* (10:41) - the degradation
   is the connection's, whatever the request.
2. `36556b2` - the storage client asks for a new connection on every request
   (`deng.cloud.clients.without_connection_reuse`). `ingest_weather` passed
   (11:22, 113/113); `ingest_odds` failed on one download that stalled on its
   own fresh connection (11:24). (The `ingest_weather` failure at 11:07 is a
   run that still had the old code: the branch switch had failed.)
3. `6972bcf` - a request that sends nothing for 15 s is cut and retried, for
   up to 10 minutes, instead of the library's 60 s per read and 120 s in all
   (`deng.cloud.lake.REQUEST_TIMEOUT`, `RETRY_BUDGET_SECONDS`). `ingest_odds`
   passed (11:38-11:51 - 13 minutes for a step that fetched nothing, the
   retries at work), then `load`, `transform`, `dq`; and the whole Dagster run
   at 13:14 passed in 15 minutes.

Both changes are tested without a cloud (`tests/test_cloud_clients.py`). They
make the pipeline independent of a long-lived connection and of single requests
answering promptly; they cannot make Cloud Shell's network fast. A run from a
laptop or a VM was not recorded.

## 9. What this run proves that the emulators could not

The [emulator evidence](cloud-pipeline-run.md#8-what-the-emulator-proves-and-what-it-does-not)
lists six things only a real project can show. Here:

| | |
|---|---|
| **IAM** | the service account's three roles are enough for every step - no more needed ([2](#2-the-pipeline-runs-as-its-service-account)) |
| **Locations** | bucket and datasets in `europe-west6`; BigQuery loaded from the bucket without a location error |
| **Partition pruning** | measured with dry runs ([6](#partition-pruning)) |
| **Cost and quotas** | the billing report was not checked in this recording; no Google quota was hit - the limit that set the pace was football-data.org's 10 requests a minute (9.5 min for eight leagues) |
| **BigQuery's strictness** | every SQL file ran unchanged ([3](#3-the-samples-day-make-cloud-run-samples)) |
| **Terraform apply** | 17 resources in a fresh project; the only manual step was enabling the Cloud Resource Manager API for `gcloud`'s login |

And one thing the emulators could not have shown at all: how the pipeline
behaves on a network that stalls - [8](#the-cloud-storage-stalls).
