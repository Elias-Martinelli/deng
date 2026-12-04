# Evidence: clean-environment reproducibility test

Recorded on **18 October 2026** in a fresh Linux container (Python 3.13,
Docker 29.8, no project state, no API keys) by following the README top to
bottom, the way a peer reviewer would (§2.6 of the project description). Commit
under test: `992e47f`, then `7eca786` with the two fixes below.

## Result per step

| Step (README order) | Result | Note |
|---|---|---|
| `git clone` + `./setup.sh` | PASS | picked Python 3.13, `Ready. 2 warning(s).` (no API keys) |
| `make doctor` | PASS | `Ready.` |
| `make test` without PostgreSQL | PASS | 77 passed, 51 skipped; 128 collected, because the orchestration module skips as one item without the extra |
| `make up` | PASS | `PostgreSQL is healthy.` |
| `make init` | PASS | 11 SQL files applied |
| `make run-samples` | PASS | `run for 2026-10-18: OK`, `data quality: 21/24 checks passed`, exit 0 |
| `make run-samples` again | PASS | raw and curated row counts unchanged (idempotent) |
| `make verify` | PASS | `verification: 3/3 queries passed` |
| `make docker-ingest` | PASS | `ingest for 2026-10-18: OK` inside the pipeline image |
| `make orchestrator` | PASS | postgres, dagster-webserver and dagster-daemon healthy, UI answers on :3000 |
| `make dagster-backfill FROM=2026-10-15 TO=2026-10-16` | **FAIL → fixed** | see finding 1 |
| `make setup-orchestrator` + `make test` with PostgreSQL | **FAIL → fixed** | 134 passed, 3 failed; see finding 2. After the fix: `137 passed` |
| `make lint` | PASS | exit 0 |

## Findings

**1. Dagster could not launch any run (code, fixed in `7eca786`).** A fresh
install resolves SQLAlchemy 2.1, which maps `postgresql://` to psycopg 3
instead of psycopg2. dagster-postgres then fails on its own
`NOTIFY run_events, %(notify_id)s` with `syntax error at or near "$1"`, so every
run launch, the backfill included, failed. The September evidence still passed
on SQLAlchemy 2.0. The orchestrator extra now pins `sqlalchemy>=2.0,<2.1`.
After the pin, both backfill partitions finished `SUCCESS` with
`INGEST_SOURCE=samples`. Without that setting they fail cleanly with
`FOOTBALL_DATA_API_KEY is not set`, as the README says.

**2. Three integration tests depended on today's date (code, fixed in
`18b90a4`).** The weather fixture's forecasts were stamped `now()` while its
matches kick off on 13/14 October, so after that date the leakage guard rightly
discarded them. The odds test asserted `is_pre_match is True`, which holds only
before match 575341 kicks off. CI on `main` turned red on 18 October for this
reason alone. The tests now stamp the fetch with the logical date and compare
the flag against the kick-off.

**3. The sample run is not fully offline (code, fixed in `b49b95d`).**
`make run-samples` still downloaded crests from `crests.football-data.org`.
Without that host, all 36 failed and `every_team_has_a_crest` turned into a
WARNING. A sample run now downloads nothing; the crest WARNING is its
constant, documented result.

**4. The expected data-quality count depends on the date (code, fixed in
`b49b95d`).** The README expected `23/24` with the current season. On 18
October the sample run gave `21/24`: the crest WARNING (finding 3) and
`no_forecast_missing_inside_horizon`, because 17 upcoming matches fall inside
the 16-day horizon but only one sample forecast exists. Both are WARNINGs, so
the exit code stayed 0. A sample run now replays the scheduled run of
2026-09-23 in Python and SQL (`meta.pipeline_now()`) and gives `22/24` with
identical tables on 19 Oct 2026, 1 Dec 2026 and 15 Mar 2027 (checked with the
database and the pipeline under a faked clock).

**5. `make test` emptied the pipeline tables (code, fixed in `de4fb97`).** The
integration tests now run in their own database, `<POSTGRES_DB>_test`.

## Environment-specific, not a repository problem

This container reaches the internet through a TLS-inspecting proxy, so
`docker build` first failed to verify pypi.org. The images were built with the
proxy's CA injected through a local copy of the Dockerfile that was not
committed. On a normal network the unchanged Dockerfile applies.

## Follow-up, 19 October 2026

The two open documentation findings are fixed in the README:

* **Finding 3 (crests):** the README no longer says the sample path works
  offline. *Local Development* now says that crests are the one part that
  needs the network, what happens without it (36 failed, run still `OK`,
  WARNING `every_team_has_a_crest`), and that the next run fetches only the
  missing ones.
* **Finding 4 (expected DQ count):** *Verification* now gives the expected
  count per case: `22/24` with network, `21/24` offline. It also names the
  WARNING checks that fail on a sample run and why. The sample fixture list
  is from matchday 1, so `form_window_is_well_populated` always fails there.

Re-checked on 19 October in a fresh database (`make init`, `make run-samples`,
`make verify`), with crest downloads blocked by the network:
`data quality: 21/24 checks passed`, `run for 2026-10-19: OK`,
`verification: 3/3 queries passed`.

---

# Final milestone: clean-environment test, 2 December 2026

Issue #99. A fresh `git clone` of `main` at `a79f33b` (the merged cloud
pipeline) into an empty directory of a fresh Linux container (Python 3.13,
Docker 29.9, Terraform 1.9, no project state, no `.env`). The README was
followed top to bottom; every command below is its own, in its order. The run
on the other student's own machine is still open (backlog 4.4, 14.5).

## Result per step

| Step (README order) | Result | Note |
|---|---|---|
| `git clone` + `./setup.sh` | PASS | Python 3.13, `Ready. 2 warning(s).` (no API keys), 19 s |
| `make doctor` | PASS | `Ready.` |
| `make test` without PostgreSQL | PASS | `203 passed, 94 skipped` - as the README says |
| `make up` | PASS | `PostgreSQL is healthy.` (see *environment* below) |
| `make init` | PASS | `applied 17 SQL file(s)` |
| `make run-samples` | PASS | `data quality: 29/31 checks passed`, `run for 2026-09-23: OK` |
| `make run-samples` again | PASS | raw 4 / odds 2 / `fact_match` 144 / form 288 / training 144 rows - unchanged |
| `make verify` | PASS | `verification: 4/4 queries passed` |
| `make docker-ingest` | PASS | `ingest for 2026-09-23: OK` inside the pipeline image |
| `make orchestrator` | PASS | postgres, dagster-webserver, dagster-daemon healthy; UI answers on :3000 |
| `INGEST_SOURCE=samples` + `make dagster-backfill FROM=2026-09-22 TO=2026-09-23` | **FAIL → fixed** | finding 1 |
| `make setup-orchestrator setup-cloud`, `pip install -e ".[ml]"`, `make test` | PASS | `302 passed, 12 skipped` (emulators down) |
| `make setup-cloud && make cloud-demo` | PASS | `data quality: 27/29`, `cloud run for 2026-09-23: OK`, `verification: 4/4` |
| `make test` with the emulators up | PASS | `314 passed` |
| `make test-cloud` | **FAIL → documented** | finding 2; `12 passed` on fresh emulators |
| `make lint` | PASS | `126 files already formatted` |
| `make tf-validate` | PASS | `Success! The configuration is valid.` |
| `make cloud-orchestrator-demo` + `cloud_daily_pipeline` partition 2026-09-23 | **FAIL → fixed** | finding 3; `SUCCESS` after the fix |
| `make docker-app` | PASS | the dashboard renders against the sample data, no exception on the page |

## Findings

**1. `INGEST_SOURCE=samples` alone did not make Dagster replay the samples
(documentation, fixed).** The README said that setting it in `.env` makes the
schedule and backfills replay the committed payloads. Both backfill partitions
failed at `raw/football_data`:
`Committed football-data samples contain CL only; set FOOTBALL_DATA_COMPETITIONS=CL for an offline replay.`
`.env.example` sets eight competitions since the multi-league product, and the
samples are Champions League only; the `make` sample targets pass
`FOOTBALL_DATA_COMPETITIONS=CL` themselves, the Dagster containers read `.env`.
With `FOOTBALL_DATA_COMPETITIONS=CL` in `.env` both partitions finished
`SUCCESS`. The README and `.env.example` now say so. The CLI also printed a
second line, `or run with --from-samples to use the committed answers.`, under
this error - wrong advice for a run that already was `--from-samples`; it is now
printed only for live runs.

**2. `make test-cloud` failed on emulators that had served two suites already
(documentation).** The BigQuery emulator had run `make cloud-demo` and the 12
emulator tests inside the full `make test`; on the third suite it grew to 5 GB,
took minutes per query and failed one with `jobInternalError: failed to add
query result to dynamic destination table`; afterwards it no longer answered
`make cloud-emulators`. After `make cloud-emulators-down && make cloud-emulators`
the same command gave `12 passed` in 3 min 25 s. The emulator keeps every
dataset in memory; the README now says to restart it before a second suite.
Not a defect of the pipeline, but a reviewer following the README in order hits
it.

**3. `make cloud-orchestrator-demo` failed with the default `.env` (code,
fixed).** The same cause as finding 1 on the cloud job: the target sets
`INGEST_SOURCE=samples` but not the competitions, so the partition failed with
the eight-league `.env`. The target now passes `FOOTBALL_DATA_COMPETITIONS=CL`
like every other sample target; re-run with the unchanged eight-league `.env`:
partition 2026-09-24 `SUCCESS`.

**Observation, not a defect:** the sample run stores `0/0 venue forecast(s)`.
After the samples' day (23 Sep) the next kick-off is 13 Oct, 20 days away and
outside the 16-day horizon, so no forecast is planned; `fact_match_weather`
gives 118 `NOT_YET_AVAILABLE`, 18 `NOT_CAPTURED`, 8 `VENUE_UNKNOWN`. The
AVAILABLE path is covered by the integration tests ([weather evidence](weather.md)).

## Environment-specific, not a repository problem

* Docker Hub answered `429 Too Many Requests` to anonymous pulls from this
  container's shared address; the daemon was pointed at the `mirror.gcr.io`
  registry mirror.
* The container's TLS-inspecting proxy made `pip` inside `docker build` fail
  certificate checks, as on 18 October; the images were built from an
  uncommitted copy of the Dockerfile that trusts the proxy's CA.

## The live path, same day

The live path was run separately with a free football-data.org key:
`make init && make dataset` - eight competitions, seasons 2023-2025, 80
requests in 11 min 20 s, `data quality: 28/31` with 0 CRITICAL failures, export
of 10,103 matches and 304 columns
([evidence](season-learning-curve-2026-12-02.md#2-the-dataset)).
