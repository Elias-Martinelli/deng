# Cloud runbook - the final pipeline in a real Google Cloud project

The cloud path is tested end to end against emulators (`make cloud-demo`, CI,
[evidence](evidence/cloud-pipeline-run.md)). This runbook runs it in the course
project and says what to record, so the assessed repository holds evidence of
the real thing. About 45 minutes; either student can do it.

Needs: Docker, `make`, Python ≥ 3.10, [Terraform](https://developer.hashicorp.com/terraform/install)
≥ 1.6, the [gcloud CLI](https://cloud.google.com/sdk/docs/install), and a
project **with billing enabled** (education credits or the free trial are
enough - the BigQuery sandbox cannot run `INSERT`/`DELETE`). Expected cost:
within the free tier.

## 1. Infrastructure (Terraform)

```bash
gcloud auth login
gcloud auth application-default login          # the identity Terraform uses: yours
cp terraform/terraform.tfvars.example terraform/terraform.tfvars
#   project_id         = "<your project>"
#   pipeline_operators = ["user:<your google account>"]
make tf-init
make tf-plan                                    # read it: 17 resources to add
make tf-apply                                   # answer yes
make tf-output                                  # paste the env block into .env
```

Record: the end of `tf-apply` (`Apply complete! Resources: 17 added`) and the
`tf-output` block.

## 2. Run as the pipeline's service account (no key file)

```bash
gcloud auth application-default login \
  --impersonate-service-account=deng-pipeline@<project>.iam.gserviceaccount.com
```

From now on the Python clients act as `deng-pipeline`, with exactly the rights
Terraform gave it. IAM changes can take a minute or two to arrive: a `403` right
after `tf-apply` usually goes away on retry.

## 3. The cloud path from the committed samples (no API key)

```bash
make setup && make setup-cloud
make cloud-run-samples      # init + ingest -> lake -> load -> transform -> dq for 2026-09-23
make cloud-verify
```

Expected: `data quality: 27/29 checks passed` (the two open WARNINGs are the
form window and the crests, as locally), `cloud run for 2026-09-23: OK`,
`verification: 4/4 queries passed`.

## 4. The live path (API key)

```bash
make cloud-run              # today's date: live answers, today's forecasts, one odds fetch
make cloud-verify
```

## 5. Orchestrated

The containers read the impersonation login of step 2 from the gcloud folder.
In `.env`, set `GCLOUD_CONFIG_DIR` to its absolute path - on a laptop
`~/.config/gcloud`, in Cloud Shell a folder under `/tmp` that changes with every
session:

```bash
sed -i "s|^GCLOUD_CONFIG_DIR=.*|GCLOUD_CONFIG_DIR=$(gcloud info --format='value(config.paths.global_config_dir)')|" .env
make orchestrator           # Dagster UI: http://localhost:3000 (Cloud Shell: Web Preview, port 3000)
make dagster-status         # cloud_daily_pipeline_schedule is listed as running
make dagster-cloud-run      # today's partition of cloud_daily_pipeline, once (DATE=... for another day)
make dagster-status         # the run: STARTED, then SUCCESS (15-25 min with eight leagues)
```

`cloud_daily_pipeline_schedule` runs because a project and a bucket are
configured; `dagster-cloud-run` starts by hand the run it would start at 06:30.

## 6. Prove the claims with queries

In the BigQuery console (replace `cl_intelligence` if you changed the prefix):

```sql
-- Safe rerun: run `make cloud-run-samples` again, then this again - same numbers.
SELECT 'raw' AS zone, COUNT(*) AS n FROM cl_intelligence_raw.football_data
UNION ALL SELECT 'snapshot', COUNT(*) FROM cl_intelligence_curated.fact_match_snapshot
UNION ALL SELECT 'prediction', COUNT(*) FROM cl_intelligence_curated.fact_match_prediction;

-- The training set a week before kick-off.
SELECT snapshot_date, match_id, days_to_kickoff, home_form_points, away_form_points,
       weather_status, market_prob_home, label_available, label_outcome_90min
FROM cl_intelligence_curated.training_snapshot
WHERE days_to_kickoff BETWEEN 6 AND 8
ORDER BY snapshot_date, match_id;

-- The run log.
SELECT pipeline_name, logical_date, status, started_at, finished_at, error_message
FROM cl_intelligence_meta.pipeline_runs
ORDER BY started_at DESC LIMIT 20;
```

Partition pruning, measured without spending anything (`--dry_run` reports the
bytes a query would read). Both queries read the same column, one day against
all days - not `COUNT(*)`, which BigQuery answers from table metadata for 0
bytes when there is no filter, so the unfiltered query would look cheaper:

```bash
bq query --use_legacy_sql=false --dry_run \
  'SELECT SUM(days_to_kickoff) FROM cl_intelligence_curated.fact_match_snapshot WHERE snapshot_date = "2026-09-23"'
bq query --use_legacy_sql=false --dry_run \
  'SELECT SUM(days_to_kickoff) FROM cl_intelligence_curated.fact_match_snapshot'
```

## 7. What to record

Create `docs/evidence/cloud-gcp-run.md` with, in this order:

1. date, commit hash, project ID (no keys, no tokens);
2. the `tf-apply` summary and the `tf-output` block;
3. the console output of `make cloud-run-samples`, `make cloud-run` and `make cloud-verify`;
4. the results of the three queries of §6 before and after a rerun;
5. screenshots: the bucket's `raw/` folder for one day; a BigQuery table's
   *Details* tab showing partitioning and clustering; the Dagster run of
   `cloud_daily_pipeline`;
6. anything that failed, with the error and what fixed it - a documented
   failure is worth more than a hidden one.

Then update the README's *Project Status* row and link the file from
[the evidence index in the README](../README.md#verification).

## 8. Afterwards

The infrastructure costs next to nothing idle. Remove it after the defence, not
before: `make tf-destroy` deletes the datasets and the bucket only when they are
empty, unless `force_destroy = true` is set in `terraform.tfvars`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `403 … storage.objects.create` or `bigquery.jobs.create` | the impersonation login is missing, or IAM has not propagated yet | step 2 again; wait a minute |
| `dataset … does not exist - run make tf-apply first` | `BIGQUERY_DATASET_PREFIX` differs from Terraform's `dataset_prefix` | copy the `tf-output` block into `.env` again |
| `Cannot read and write in different locations` | bucket and datasets in different regions | keep `GCP_REGION` = Terraform's `region` (default `europe-west6`) |
| `DML over table … is not supported` | the BigQuery sandbox (no billing) | enable billing on the project |
| `GCP_PROJECT_ID and GCS_RAW_BUCKET not set` | `.env` misses the `tf-output` block | step 1, last command |
| `403 … does not have serviceusage.services.use` (Cloud Shell) | Cloud Shell sets `GOOGLE_CLOUD_QUOTA_PROJECT`, so every request names a quota project the service account may not use | `unset GOOGLE_CLOUD_QUOTA_PROJECT` in every new Cloud Shell tab |
| `storage.googleapis.com … Read timed out`, then `RetryError: Timeout of … exceeded` (Cloud Shell) | Cloud Shell's network to Cloud Storage: a reused connection gets slower with every request, and single requests stall at random | the code opens a connection per request (`deng.cloud.clients`) and retries a request that sends no data for 15 s, for up to 10 minutes (`deng.cloud.lake`); if a step still fails, rerun just that step: `.venv/bin/python -m deng.cloud ingest --only <source>` - or run from a laptop or VM instead |
| `terraform: command not found` (Cloud Shell) | Cloud Shell no longer ships Terraform | install the binary into `~/bin` from [releases.hashicorp.com](https://releases.hashicorp.com/terraform/) - it survives between sessions |
