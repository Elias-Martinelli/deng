# Architecture v1.0 (Final)

Status: the final milestone (repository deadline 10 December 2026). Builds on
[v0.1](architecture-v0.1.md) (the pitch), [v0.2](architecture-v0.2.md) (the
midterm, local) and [v0.3](architecture-v0.3.md) (the multi-league training
product). The decisions behind the cloud path are recorded in
[ADR-007](../adr/ADR-007-cloud-lake-and-warehouse.md).

![Final architecture: one ingestion, two targets](../architecture-final.svg)

## 1. The solution in one paragraph

Five sources are asked once a day by one ingestion. In production every answer
goes **straight from the API into a Cloud Storage bucket** - one object per
question and day, the payload unchanged in a JSON envelope with its provenance.
BigQuery loads each ingestion date from the bucket into a partitioned raw
dataset, and SQL builds typed staging tables and a curated **star schema**
around `fact_match` - team, venue and date dimensions; form, weather, odds and
forecast facts - plus the training table **`fact_match_snapshot`**, one row per
upcoming match per run date, holding only what was known that day. Every step
records itself in a run log, and 29 data-quality checks judge the result; a
CRITICAL failure fails the run. Terraform provisions the bucket, the four
datasets and a least-privilege service account; Dagster schedules the daily
run; everything also runs locally on PostgreSQL (development, tests, the
dashboard) and against Cloud Storage and BigQuery emulators (reviewers without
a Google account, CI).

## 2. The cloud path as built

```mermaid
flowchart LR
    subgraph EXT["Internet"]
        FD["football-data.org"]
        OSM["OpenStreetMap"]
        CR["crest images"]
        OM["Open-Meteo"]
        OD["The Odds API"]
    end

    subgraph RUN["Wherever Docker runs (laptop, VM)"]
        DAG["Dagster: cloud_daily_pipeline<br/>daily partitions, 06:30 Zurich<br/>transient-only retries"]
        ING["deng.cloud.ingest<br/>same sources, plans, contracts<br/>as the local ingestion"]
    end

    subgraph GCP["Google Cloud project - provisioned by Terraform"]
        GCS[("Cloud Storage bucket<br/>raw/&lt;table&gt;/ingestion_date=&lt;day&gt;/&lt;key&gt;.json<br/>versioned, private")]
        subgraph BQ["BigQuery, europe-west6"]
            RAW[("&lt;prefix&gt;_raw<br/>5 tables, partition ingestion_date")]
            STG[("&lt;prefix&gt;_staging<br/>typed, rebuilt each run")]
            CUR[("&lt;prefix&gt;_curated<br/>dim_team · dim_venue · dim_date<br/>fact_match · form · weather · odds · prediction<br/>fact_match_snapshot + views")]
            META[("&lt;prefix&gt;_meta<br/>pipeline_runs · dq_results")]
        end
        SA["service account deng-pipeline<br/>objectUser (bucket) · dataEditor (datasets) · jobUser"]
    end

    FD & OSM & CR & OM & OD --> ING
    DAG --> ING
    ING -->|"one object per question and day"| GCS
    GCS -->|"load job → landing → swap one partition"| RAW
    RAW -->|"SQL chains, one transaction each"| STG --> CUR
    DAG --> META
    CUR -->|"read-only"| DS["data scientist<br/>training_snapshot"]
```

A daily run, step by step:

| Step | Command | Writes | Idempotent because | On failure |
|---|---|---|---|---|
| ingest | `python -m deng.cloud ingest` | `gs://…/raw/<table>/ingestion_date=<D>/` | object name = question + day; a rerun overwrites | permanent API error or contract violation: run fails, nothing of the day written for football and weather; transient: retried 1 → 2 → 4 min |
| load | `… load --date D` | `<prefix>_raw.<table>`, partition D | land the day, then delete + insert that partition in one transaction | transaction rolls back; previous partition stays |
| transform | `… transform --date D` | staging, curated; history partition D | each file replaces the slice it owns; chains are transactions | chain rolls back; previous product stays |
| dq | `… dq --date D` | `<prefix>_meta.dq_results` | appends one result set per run, stamped | CRITICAL fails the run (exit 1, Dagster failure) |

Every step writes a row to `<prefix>_meta.pipeline_runs` before it starts
(RUNNING) and closes it with SUCCESS or FAILED and the error text.

## 3. Evolution: v0.1 → v0.2 → v0.3 → v1.0

| Topic | v0.1 (pitch) | v0.2 (midterm) | v0.3 (multi-league) | **v1.0 (final)** |
|---|---|---|---|---|
| Sources | football-data.org, Open-Meteo, a venues CSV | five sources, OpenStreetMap replaces the CSV, odds added | + eight competitions, past seasons cached, dated team context | same five on the cloud path; team context and world ranking stay local (ADR-007 §10) |
| Raw zone | PostgreSQL locally, GCS `…/<run_id>.json` later | PostgreSQL, upsert per question and day | unchanged | **GCS bucket is the system of record**; object name deterministic per question and day; BigQuery raw loaded from it |
| Ingestion order | one job interleaving extract and transform | ingest everything first; ingestion reads only APIs, `data/`, raw | unchanged | the same rule in the cloud: planning reads answered by the lake, never by BigQuery staging/curated (`test_layering.py` covers both) |
| Transformation | SQL, MERGE in BigQuery | plain SQL files, upserts, three transactions | + training chain | BigQuery twins of the SQL files; each owns a table slice (DELETE + INSERT); one transaction per chain; **no MERGE** (ADR-007 §4) |
| Warehouse | one dataset `cl_intelligence` | - | - | **four datasets** = zones and IAM boundary |
| Data model | facts, dims, snapshot, dim_date | 2 dims, 5 facts, `model_features` view; snapshot deferred | + wide `match_training_features` | star schema in BigQuery + **`dim_date`** + **`fact_match_snapshot`** + `training_snapshot` view |
| Partitioning | `fact_match` by day, snapshot by `snapshot_date` | (PostgreSQL indexes) | - | match facts by **month** of `match_date`; history by day (`as_of_date`, `snapshot_date`); snapshot clustered by `days_to_kickoff` |
| Data quality | SQL checks, fail the run | 24 checks in `meta.dq_results` | 31 | 29 checks in BigQuery, incl. 4 snapshot leakage guards |
| Orchestration | orchestrator open | Dagster, daily partitions, odds job | + training asset | + **`cloud_daily_pipeline`** (4 assets, same partitions, 06:30) |
| Infrastructure | Terraform: bucket, dataset, SA, IAM | - | - | **Terraform**: bucket (versioned, private), 4 datasets, SA, least-privilege IAM, impersonation instead of keys |
| Reproducibility | Docker Compose | `setup.sh`, samples, pinned deps, CI | unchanged | + **emulators** in Compose and CI, parity test PostgreSQL ↔ BigQuery |

What never changed: raw first, three layers, every answer stored unchanged with
its provenance, a daily batch keyed by a logical date, reruns that cannot
duplicate, point-in-time features, and the cloud target itself (GCS +
BigQuery via Terraform).

## 4. Lessons learned in the final phase

1. **Idempotency belongs in the layout, not in every query.** A deterministic
   object name per question and day makes a rerun an overwrite. A transform file
   that owns one table slice and replaces it makes a rerun a replacement. Neither
   needs a "have I seen this before" check.
2. **For small data a rebuild beats a guarded upsert.** Locally, staging needs
   "only overwrite with newer data" so a backfill cannot roll it back. In
   BigQuery current state is rebuilt from the whole raw zone, so the question
   does not arise - at the price of a scan that grows with the history.
3. **Point in time is a property of the inputs.** The snapshot for day D reads
   only answers stored on or before D. Computing it from today's current-state
   tables would have been simpler and silently wrong for every rebuilt day.
4. **An emulator is a second engine, not BigQuery.** It made the cloud path
   testable without an account, but it rejects valid SQL (MERGE from a query,
   unary minus on a column, partition decorators) and accepts different
   semantics (`TIMESTAMP_DIFF(…, DAY)` counted calendar days). Writing to the
   intersection and testing **parity with PostgreSQL** caught the difference.
5. **No key is the easiest key to protect.** Impersonating the service account
   gives short-lived tokens; nothing to rotate, nothing to leak into git, an
   image or the Terraform state.
6. **Listed is not served.** The API's catalogue shows 47 Champions League
   seasons, and for two milestones that read as "history is a dial". Asking for
   each one showed the free tier stops at 2023/24. The number of training
   seasons is therefore a measured ceiling plus a learning curve - two seasons
   beat one with an interval that excludes zero - not a guess
   ([ADR-008](../adr/ADR-008-training-seasons.md)).

## 5. Known gaps after the final milestone

* **One recorded run in the course project, not a running service.** On 4 and
  6 December 2026 the whole path ran in the real Google Cloud project, following
  the [cloud runbook](../cloud-runbook.md): Terraform applied 17 resources, the
  samples' day and a live day of eight leagues verified `4/4`, and two Dagster
  runs ended `SUCCESS` ([evidence](../evidence/cloud-gcp-run.md)). The run found
  one thing the emulators could not: Cloud Storage reads that stalled on a reused
  connection, fixed in `36556b2` and `6972bcf`. CI and reviewers still use the
  emulators.
* **The orchestrator runs where Docker runs**, not in Google Cloud. A Cloud Run
  job with Cloud Scheduler, or a small VM, would be the next step; the code does
  not change, only where it is started.
* **The wide multi-league export** (rolling windows, team context, world
  ranking) is a PostgreSQL product; the cloud warehouse carries the star schema
  and the snapshot.
* **Intraday odds refresh** runs on the local job only; the cloud job fetches
  once a day under the same budget rules.
* **The dashboard reads PostgreSQL.** Pointing it at BigQuery would cost a query
  per page view against a free-tier quota, for no assessed benefit.
* **The daily rebuild scans the whole raw zone.** Fine inside the free tier for
  several seasons; the newest answer per question, or incremental staging per
  partition, is the step when it is not.

## 6. Division of responsibilities

The ownership table of [v0.1 §6](architecture-v0.1.md#6-division-of-responsibilities-proposal)
and the README stays the reference for who answers for which part. The cloud
path arrived as one branch (`feat/cloud-pipeline`); before the submission each
part is reviewed by the student who did not write it, and both must be able to
explain all of it in the defence.
