# Rubric Checklist

Translation of the official DENG HS26 project description
(`DENG_HS26_Project_Description.pdf`) into technical requirements. A row is
**DONE** only when technical evidence exists in the repository; plans are TODO.

Status values: TODO · IN PROGRESS · DONE · NOT APPLICABLE

## General requirements (§1.1, §1.4)

| Requirement | Milestone | Status | Implementation | Evidence | Open Tasks |
|---|---|---|---|---|---|
| Use case with problem, end user and data product; transformations linked to it | M1 | DONE | `docs/use-case.md` | document present, transformations listed per table | refine after API exploration |
| Documented data source: provenance, access, format, schema, update frequency, volume, DQ risks | M1 | DONE | `docs/data-sources.md`, `docs/evidence/api-exploration.md`, ADR-001, ADR-005 | five sources (football-data.org, Open-Meteo, The Odds API, OpenStreetMap, crest images); real payloads committed per source; 13 contract tests; measured volumes and rate limits | seasons older than 2023 untested (1.8) |
| Modular batch ingestion; full vs. incremental, frequency and failure behaviour justified | MIDTERM | DONE | one file per source in `src/deng/sources/`, one runner in `src/deng/ingestion/runner.py`, one CLI command `ingest [--only …]` | 161 tests pass, incl. `tests/test_layering.py`: ingestion reads the APIs, `data/` and the raw zone – never staging or curated; payload contracts before every football and weather write (`tests/test_contracts.py`); failure matrix `docs/failure-behaviour.md`; `docs/evidence/local-pipeline-run.md` §1–§6, `docs/evidence/weather.md` | – |
| PostgreSQL locally | MIDTERM | DONE | `sql/schema/001..017` (013–017: the multi-league training product, ADR-006), `src/deng/database/` | one raw table per source (`football_data`, `open_meteo`, `odds_api`, `team_crests`, `osm_venues`) plus staging and curated; 458 matches and 60 clubs curated with the seasons 2023 + 2024; evidence §1–§5 | – |
| Cloud storage + warehouse (GCS, BigQuery) in the final solution | FINAL | DONE | `src/deng/cloud/` (lake, ingestion, warehouse, checks, CLI), `sql/bigquery/`, ADR-007 | run in the course project on 4 and 6 Dec 2026: bucket `deng-football-predictions-deng-lake` and four datasets in `europe-west6`, samples' day and a live day of eight leagues `4/4` verified (`docs/evidence/cloud-gcp-run.md`); the same path on the emulators: `docs/evidence/cloud-pipeline-run.md`; 12 integration tests incl. BigQuery = PostgreSQL | – |
| Transformations justified in README | MIDTERM | DONE | `sql/transform/` (16 files; 450–500 build the multi-league training product), README §Transformation | football 110–112/210–240, venues 305, weather 310–330, odds 410–420, plus the view `curated.model_features` (011); per-step justification; transformation, weather and odds tests | – |
| Orchestration: schedule, dependencies, reruns, retries, backfills | MIDTERM | DONE | Dagster `daily_pipeline` + schedule, transient-only retries | evidence §2, §3, §6, §12; `tests/test_orchestration.py`; `docs/failure-behaviour.md` (transient vs. permanent, database down, schema drift) | – |
| Terraform for GCP resources; no hard-coded secrets | FINAL | DONE | `terraform/` (bucket, 4 datasets, service account, IAM); operators impersonate the account - no key file exists; `.gitignore` rules for tfstate/tfvars/keys | `make tf-apply` in the course project: `Resources: 17 added` (`docs/evidence/cloud-gcp-run.md` §1), the pipeline ran as the service account by impersonation (§2); CI job `cloud` runs fmt + validate; secrets scan of repo clean | – |
| Reproducibility: clone → README → run assessed stages | MIDTERM / FINAL | IN PROGRESS | `setup.sh`, `Makefile`, `--from-samples` lets a reviewer run without an API key – including the OpenStreetMap answers in `data/sample/openstreetmap/`; every dependency pinned in `constraints.txt`; database tests in their own `<POSTGRES_DB>_test`; the cloud path without a Google account: `make cloud-demo` (pinned emulator images) | `make run-samples`, `make cloud-demo`; 317 tests (CI: lint and tests on 3.10 and 3.12, plus a cloud job: Terraform validate and the cloud path on the emulators); evidence reproducible; clean-environment test in a fresh container, 18 Oct, and of the final with the cloud path, 2 Dec (`docs/evidence/clean-environment-test.md`, three findings fixed) | on the other student's machine (4.4) |
| Repository: code, config, diagrams, setup, verification, known limitations | all | IN PROGRESS | `README.md`, `docs/architecture/`, `docs/use-case.md` §Limitations; diagrams `docs/architecture-final.svg`, `-overview.svg`, `-detail.svg`, `-target.svg`; `docs/cloud-runbook.md` | `docs/architecture/architecture-v1.0.md`, `docs/failure-behaviour.md`, `docs/evidence/cloud-pipeline-run.md` | clean-environment test on the other student's machine (4.4) |

## Milestone 1 – initial pitch (§1.5, §2.2 – 10 points)

| Requirement | Milestone | Status | Implementation | Evidence | Open Tasks |
|---|---|---|---|---|---|
| Selected dataset and source system | M1 | DONE | `docs/data-sources.md`, ADR-001 (ACCEPTED) | comparison of 3 football + 3 weather sources; verified against the live API | – |
| User / stakeholder and analytics or ML use case | M1 | DONE | `docs/use-case.md` | – | – |
| Expected output / data product | M1 | DONE | `docs/use-case.md` §Data product | table list with grain | – |
| Data characteristics, risks, challenges | M1 | DONE | `docs/data-sources.md`, `docs/use-case.md` §Limitations, evidence §5–§11 | measured: 144 matches, 11 of 36 clubs without domestic data, inconsistent API aggregates | – |
| Initial ingestion and storage strategy | M1 | DONE | `docs/architecture/architecture-v0.1.md` §2, ADR-003 | – | – |
| Architecture v0.1 incl. division of responsibilities | M1 | DONE | `docs/architecture/architecture-v0.1.md` (Mermaid, §6), rendered as `docs/architecture-overview.svg` / `-detail.svg` / `-target.svg` | §6 names both students per area with the other as reviewer; the same table is slide 10 of the pitch | – |
| Initial README | M1 | DONE | `README.md` | – | – |
| Short project plan / backlog | M1 | DONE | `docs/project-backlog.md` | – | – |
| Pitch (10 min): feasibility, source understanding, ingestion/storage reasoning, answers to questions | M1 | DONE | delivered on 1 Oct 2026: `docs/pitch/initial-project-pitch-2026-10-01.pptx` (8 slides), outline `docs/pitch/slides.md`, notes `docs/pitch/speaker-notes.md` | the deck as presented; `docs/pitch/questions.md`: 16 expected questions with short answers incl. full vs. incremental, behaviour at 100× data, Dagster vs. Airflow, data quality and licences; `docs/code-walkthrough.md` for questions that go past the slides | – |

## Midterm (§1.6, §2.3 – 40 points)

| Requirement | Milestone | Status | Implementation | Evidence | Open Tasks |
|---|---|---|---|---|---|
| Modular batch-ingestion script loading source data into storage (4 pts) | MIDTERM | DONE | five sources + one ingestion runner + raw loader + CLI | evidence §1, weather evidence §3; `ingest --only openstreetmap` replaced the hand-run `scripts/build_venues.py` | – |
| Local PostgreSQL with loaded, queryable data (2 pts) | MIDTERM | DONE | five raw tables, `meta.pipeline_runs`, staging and curated | `make verify`: 14 checks in 3 files, evidence §5 | – |
| Docker Compose with required services on a common network (3 pts) | MIDTERM | DONE | `docker-compose.yml`, `Dockerfile` | executed on an empty volume: postgres, Dagster webserver + daemon, pipeline and app images (evidence §11, §12) | clean-environment test (4.4) |
| Orchestrator runs and schedules ingestion, supports reruns/backfills (3 pts) | MIDTERM | DONE | Dagster in Compose, daily partitions, schedule RUNNING | evidence §12, ADR-002 | – |
| ≥ 1 justified transformation supporting the use case | MIDTERM | DONE | `fact_match`, `fact_team_match_form`, `fact_match_weather`, `fact_match_prediction`, `fact_bookmaker_odds`, view `model_features` | point-in-time form; leakage guard tested and recomputed from the tables in the dashboard | – |
| Architecture v0.2 reflecting implementation experience | MIDTERM | DONE | `docs/architecture/architecture-v0.2.md` plus `docs/architecture-overview.svg` (ingest → transform → data product), `-detail.svg` (sources, raw/staging/curated, platform), `-target.svg` (local today vs. cloud for the final) | 11 changed decisions with their reasons, 7 lessons learned; diagrams match the code after the restructure | – |
| Complete setup, execution, verification instructions | MIDTERM | IN PROGRESS | README §Local Development, §Docker, §Workflow Orchestration, §Verification (incl. the expected DQ count per case) | followed top to bottom in a fresh container, 18 Oct; both documentation findings fixed | run by the other student (14.5) |
| Peer reproducibility (5 pts): independent execution by peers | MIDTERM | IN PROGRESS | `setup.sh`, `make run-samples` (no API key), `docs/evidence/clean-environment-test.md` | fresh-container run: every README step passes after two fixes | 4.4 on the other student's machine |
| Oral defence (18 pts): architecture, ingestion/storage decisions, orchestration, reliability, evidence | MIDTERM | TODO | ADRs, evidence folder | – | question bank, both students |
| Submit repo link + commit hash/tag via ILIAS by **22 Oct 2026 15:30** | MIDTERM | TODO | – | – | tag `midterm` |

## Final (§1.7, §2.4 – 50 points)

| Requirement | Milestone | Status | Implementation | Evidence | Open Tasks |
|---|---|---|---|---|---|
| Terraform provisions GCS bucket + BigQuery dataset (3 pts) | FINAL | DONE | `terraform/`: versioned private bucket (uniform access, public-access prevention, 30-day cleanup of overwritten objects), datasets `<prefix>_raw/_staging/_curated/_meta`, service account with `storage.objectUser` / `bigquery.dataEditor` / `bigquery.jobUser`, impersonation; variables, outputs (`make tf-output` prints the `.env` block), `terraform/README.md`, `make tf-init/plan/apply/destroy` | applied in the course project on 4 Dec 2026, 17 resources (`docs/evidence/cloud-gcp-run.md` §1); validate + offline plan (emulator evidence §1); provider build pinned in `.terraform.lock.hcl` | – |
| Orchestrated, schedulable pipeline source → cloud data lake; production path must not depend on local storage (3 pts) | FINAL | DONE | `src/deng/cloud/ingest.py`: API → memory → bucket, deterministic object names `raw/<table>/ingestion_date=<day>/<key>.json`; planning reads answered by the lake (`lake_reads.py`); Dagster `cloud_daily_pipeline`, daily partitions, 06:30 | evidence §2–§4 (lake listing, rerun: same 42 objects, same answers); `tests/test_cloud_ingest.py`, `tests/test_cloud_lake.py`; layering test covers the cloud ingestion; Dagster job tested on the emulators; in the course project: schedule `RUNNING`, Dagster runs for 2026-12-04 and 2026-12-06 `SUCCESS`, a live day of eight leagues written to the bucket (`docs/evidence/cloud-gcp-run.md` §4, §5, §7) | – |
| Transformation pipeline data lake → curated BigQuery tables (3 pts, with warehouse design) | FINAL | DONE | load jobs from the bucket per day (land and swap), `sql/bigquery/transform/` (15 files, one transaction per chain), `python -m deng.cloud transform` | evidence §2, §5; parity test: the BigQuery product equals the PostgreSQL product for the same day; in the course project every SQL file ran unchanged on BigQuery, `27/29` checks on both days, safe rerun with unchanged counts (`docs/evidence/cloud-gcp-run.md` §3, §4, §6) | – |
| Analytical data model; grain stated per final table; facts/dimensions identified | FINAL | DONE | `docs/data-model.md` (local and BigQuery sections); grains as COMMENT ON TABLE (PostgreSQL) and table descriptions (BigQuery) | BigQuery: 3 dimensions (`dim_team`, `dim_venue`, `dim_date`), 6 facts incl. the training table `fact_match_snapshot` (one upcoming match per run date), 6 views incl. `training_snapshot`; 126 snapshot rows for the samples' day | – |
| Partitioning and clustering justified by query patterns | FINAL | DONE | `sql/bigquery/schema/` | ADR-007 §5 and `docs/data-model.md` (grain, role, partition, cluster per table, each with the query it serves); pruning measured with dry runs in the course project: one day of `fact_match_snapshot` 2,016 bytes vs. 13,624 for all days (`docs/evidence/cloud-gcp-run.md` §6, partitioning screenshot §7) | – |
| Data-quality checks, failure handling, safe reruns (2 pts) | FINAL | DONE | 31 checks in PostgreSQL, 29 in BigQuery (`src/deng/cloud/quality.py`, 5 of them for the snapshot's leakage rules), persisted per run; one transaction per transformation chain; land-and-swap loads; contracts before the first write of the day | `29/31` after `make run-samples`, `27/29` on the cloud path (the same two WARNINGs); `docs/failure-behaviour.md` (C1–C9 for the cloud); cloud evidence §4 (rerun), §5 (rebuild from the bucket), §6 | – |
| Documentation, configuration examples, verification queries, known limitations (2 pts) | FINAL | DONE | README §Google Cloud Architecture and §Known Limitations, `docs/cloud-runbook.md`, `terraform/README.md`; `.env.example`, `terraform/terraform.tfvars.example`, `terraform/backend.tf.example`; `sql/bigquery/verify/` | `make cloud-verify`: 4/4 (evidence §2); what the emulator does not prove (evidence §8) | – |
| Final architecture + evolution from v0.1 | FINAL | DONE | `docs/architecture/architecture-v1.0.md`, `docs/architecture-final.svg`, ADR-007 | evolution v0.1 → v0.2 → v0.3 → v1.0 in one table, lessons of the final phase | – |
| Peer reproducibility (5 pts) | FINAL | IN PROGRESS | both paths without credentials: `make run-samples`, `make cloud-demo`; CI | `docs/evidence/clean-environment-test.md` (midterm state) | clean-environment test of the final (16.5) |
| Oral defence (27 pts) | FINAL | IN PROGRESS | `docs/pitch/questions.md` (incl. "Finale Verteidigung: der Cloud-Pfad"), `docs/code-walkthrough.md` (Stop 10: the cloud path) | – | rehearse |
| Submit via ILIAS by **10 Dec 2026 20:00** | FINAL | TODO | – | – | tag `final` |

## Cross-cutting conditions (§1.2, §1.3, §2.7)

| Requirement | Milestone | Status | Implementation | Evidence | Open Tasks |
|---|---|---|---|---|---|
| Both students contribute; Git history shows meaningful contributions | all | IN PROGRESS | branch + PR workflow, conventional commits | – | second student's commits |
| Both students understand the complete architecture | all | TODO | ADRs, question bank | – | mutual reviews |
| Credentials never committed; `.env.example` provided; permissions documented | all | DONE (for current state) | `.env.example`, `.gitignore`; impersonation instead of service-account keys | no secrets in history (checked); permissions in `terraform/README.md` and ADR-007 §7 | – |
| Large datasets not committed; acquisition instructions instead | all | DONE (for current state) | `data/raw/` ignored, `make explore` fetches samples | – | keep samples < 1 MB |
| Known limitations documented honestly | all | DONE (for current state) | `docs/use-case.md` §Limitations, README §Known Limitations | cloud: what the emulator does not prove (`docs/evidence/cloud-pipeline-run.md` §8), ADR-007 disadvantages | – |
| Peer reviews of two other teams (5 pts each milestone) | MIDTERM / FINAL | TODO | – | – | due 12 Nov / 31 Dec |
