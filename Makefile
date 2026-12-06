# Entry point for every workflow in this repository: `make help` lists the targets.
#
# Make in four sentences, for readers who rarely use it:
#   * `name: ## text` defines a target; `make help` prints every line with `##`.
#   * Recipe lines must start with a TAB; `@` in front hides the command itself.
#   * `$(VAR)` is a Make variable; `$$` passes a literal `$` to the shell, so
#     shell variables and $(...) inside recipes are written `$$var`, `$$(...)`.
#   * .PHONY marks targets that are commands, not files - otherwise a file
#     called `test` would make `make test` think there is nothing to do.
#
# Two interpreter variables, because they answer two different questions:
#   PYTHON – which interpreter builds the virtualenv? The newest one on this
#            machine that satisfies our minimum (3.10). Overridable:
#            `make setup PYTHON=python3.12`.
#   PY     – which interpreter runs our code? The one inside .venv if it exists,
#            otherwise python3 (that is the case inside the Docker image, where
#            dependencies are installed system-wide).
# This keeps the targets working whether or not the venv is activated, and it
# stops an unrelated active environment (conda, pyenv) from being used by accident.

VENV := .venv
MIN_PYTHON := 3.10
# The candidate must satisfy the version floor AND be able to build a venv.
# Checking `import venv` alone is not enough: on Debian/Ubuntu `python3.12`
# without the python3.12-venv package imports venv happily and then fails at
# creation time with "ensurepip is not available". Importing ensurepip is the
# check that matches what we actually do with the interpreter.
PYTHON ?= $(shell for c in python3.13 python3.12 python3.11 python3.10 python3; do \
	command -v $$c >/dev/null 2>&1 && \
	$$c -c 'import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' \
	  2>/dev/null && \
	{ echo $$c; break; }; done)
PY := $(if $(wildcard $(VENV)/bin/python),$(VENV)/bin/python,python3)

.PHONY: help setup setup-app lock test test-integration lint format explore doctor clean \
        up down logs ps psql init ingest ingest-samples transform dq run run-samples odds \
        backfill verify docker-ingest docker-app reset app notebook \
        setup-orchestrator orchestrator dagster-dev dagster-backfill dagster-cloud-run \
        dagster-status venues docker-ready \
        setup-cloud tf-init tf-validate tf-plan tf-apply tf-output tf-destroy \
        cloud-init cloud-ingest cloud-load cloud-transform cloud-dq cloud-run cloud-run-samples \
        cloud-backfill cloud-verify cloud-emulators cloud-emulators-down cloud-demo test-cloud \
        cloud-orchestrator-demo

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-19s %s\n", $$1, $$2}'

setup:  ## Create a virtualenv and install the package, dev tools and the dashboard
	@if [ -z "$(PYTHON)" ]; then \
		echo "ERROR: no Python >= $(MIN_PYTHON) that can create a virtualenv was found."; \
		echo "  Interpreters on PATH:"; \
		for c in python3.13 python3.12 python3.11 python3.10 python3; do \
			command -v $$c >/dev/null 2>&1 && \
			echo "    $$c $$($$c --version 2>&1 | cut -d' ' -f2)$$( \
				$$c -c 'import venv, ensurepip' 2>/dev/null || echo '  <- venv/ensurepip missing')"; \
		done; \
		echo "  Debian/Ubuntu/WSL: sudo apt install python3-venv   (or python3.12-venv)"; \
		echo "  Already have one?  make setup PYTHON=/path/to/python3.12"; \
		exit 1; \
	fi
	@if [ -x $(VENV)/bin/python ] && ! $(VENV)/bin/python -c \
		'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then \
		echo "Existing $(VENV) uses an unsupported Python – recreating it."; rm -rf $(VENV); \
	fi
	@echo "Using $(PYTHON) ($$($(PYTHON) --version 2>&1))"
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -c constraints.txt -e ".[dev,app]"
	@test -f .env || cp .env.example .env
	@echo ""
	@echo "Setup complete. Next:"
	@echo "  1. add your free key to .env  (FOOTBALL_DATA_API_KEY=...)"
	@echo "  2. make doctor   – check the environment"
	@echo "  3. make test     – run the unit tests (no network needed)"

# constraints.txt pins every dependency of every extra for all supported Python
# versions at once (--universal), so pip on 3.10 and on 3.13 both find their
# line. Without it a clean clone installs whatever is newest that day - which
# is how SQLAlchemy 2.1 once broke Dagster runs. uv is only needed here, never
# for installing: setup, Docker and CI use plain pip with `-c constraints.txt`.
lock:  ## Re-resolve constraints.txt after changing pyproject.toml (needs uv)
	uv pip compile pyproject.toml --all-extras --universal --python-version $(MIN_PYTHON) \
		--custom-compile-command "make lock" --quiet -o constraints.txt

doctor:  ## Check that the environment is ready (interpreter, package, .env, API key)
	@$(PY) scripts/doctor.py

# The tests marked `postgres` skip themselves when no database is reachable
# (tests/conftest.py), so this works on a laptop without Docker and runs the
# full suite where PostgreSQL is up.
test:  ## Run all tests; the database tests skip when no PostgreSQL is reachable
	$(PY) -m pytest

lint:  ## Static checks (ruff)
	$(PY) -m ruff check .
	$(PY) -m ruff format --check .

format:  ## Auto-format code
	$(PY) -m ruff format .
	$(PY) -m ruff check --fix .

venues:  ## Look up stadium coordinates at OpenStreetMap (once per season; a normal run skips it)
	$(PY) -m deng.pipeline ingest --only openstreetmap

explore:  ## API exploration: fetch small samples from football-data.org (needs FOOTBALL_DATA_API_KEY)
	$(PY) scripts/explore_football_api.py

# --- Docker environment -----------------------------------------------------

# Every target that needs the Docker daemon depends on this one: it fails fast
# with the command to start Docker when the daemon does not answer. It never
# starts Docker Desktop itself - that stays the user's decision.
docker-ready:  ## Check that Docker is running; says how to start it if not
	@scripts/check_docker.sh

# `up -d` returns as soon as the container exists, not when the database accepts
# connections. The loop polls Docker's health status (defined by the healthcheck
# in docker-compose.yml) for up to 60 s, so the next command cannot race it.
up: docker-ready  ## Start PostgreSQL and wait until it is healthy
	docker compose up -d postgres
	@echo "waiting for PostgreSQL to become healthy..."
	@for i in $$(seq 1 30); do \
		state=$$(docker inspect -f '{{.State.Health.Status}}' deng-postgres 2>/dev/null || echo starting); \
		[ "$$state" = "healthy" ] && { echo "PostgreSQL is healthy."; exit 0; }; \
		sleep 2; \
	done; echo "PostgreSQL did not become healthy - check: make logs"; exit 1

down:  ## Stop the containers (keeps the data volume)
	docker compose down

reset:  ## Stop the containers AND delete all data
	docker compose down -v

logs: docker-ready  ## Follow the PostgreSQL logs
	docker compose logs -f postgres

ps: docker-ready  ## Show container status
	docker compose ps

# $${VAR:-default}: the shell's "value or default" - works with or without .env.
psql: docker-ready  ## Open a psql shell in the database container
	docker compose exec postgres psql -U $${POSTGRES_USER:-deng} -d $${POSTGRES_DB:-cl_intelligence}

# --- Pipeline ---------------------------------------------------------------

init:  ## Create schemas and tables (idempotent)
	$(PY) -m deng.pipeline init

ingest:  ## Ask all five sources and store the answers (needs FOOTBALL_DATA_API_KEY)
	$(PY) -m deng.pipeline ingest

ingest-samples:  ## Ingest from the committed sample payloads (no API key needed)
	FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.pipeline ingest --from-samples

transform:  ## raw -> staging -> curated for today
	$(PY) -m deng.pipeline transform

odds:  ## Ask The Odds API if the budget rules allow (needs ODDS_API_KEY)
	$(PY) -m deng.pipeline ingest --only odds

dq:  ## Run the data-quality checks and persist the results
	$(PY) -m deng.pipeline dq

run:  ## Full daily sequence: ingest all five sources -> transform -> data-quality checks
	$(PY) -m deng.pipeline run

run-samples:  ## Same sequence from the committed payloads (no API key needed)
	FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.pipeline run --from-samples

# The CLI backfill re-ingests raw payloads only; `make dagster-backfill` runs
# the whole chain (ingest -> transform -> crests -> weather -> checks) per day.
backfill:  ## Re-ingest raw data for a date range: make backfill FROM=2026-09-01 TO=2026-09-10
	$(PY) -m deng.pipeline backfill --from $(FROM) --to $(TO)

verify:  ## Run the verification queries; non-zero exit when a check fails
	$(PY) -m deng.pipeline verify

docker-ingest: docker-ready  ## Run init + ingestion inside the container image (proves the image works)
	docker compose run --rm pipeline init
	docker compose run --rm -e FOOTBALL_DATA_COMPETITIONS=CL pipeline ingest --from-samples

docker-app: docker-ready  ## Start the Streamlit viewer in a container on http://localhost:8501
	docker compose --profile app up -d --build app

test-integration:  ## Run only the tests that need PostgreSQL
	$(PY) -m pytest -v -m postgres

# --- Orchestration (Dagster) --------------------------------------------------

setup-orchestrator:  ## Install the Dagster extra into .venv (for dagster-dev and its tests)
	$(VENV)/bin/pip install -c constraints.txt -e ".[dev,orchestrator]"

orchestrator: docker-ready  ## Start PostgreSQL + Dagster (webserver, daemon); UI on http://localhost:3000
	docker compose up -d --build postgres dagster-webserver dagster-daemon
	@echo "Dagster UI: http://localhost:$${DAGSTER_PORT:-3000}"

# DAGSTER_HOME=.dagster: without it `dagster dev` keeps its run history in a
# temporary directory that is gone after the process ends.
dagster-dev:  ## Run Dagster locally without Docker (needs setup-orchestrator and a reachable PostgreSQL)
	mkdir -p .dagster && DAGSTER_HOME=$(CURDIR)/.dagster $(VENV)/bin/dagster dev -m deng.orchestration.definitions

dagster-backfill: docker-ready  ## Backfill through Dagster: make dagster-backfill FROM=2026-09-15 TO=2026-09-17
	docker compose exec dagster-webserver dagster job backfill -j daily_pipeline \
		--from $(FROM) --to $(TO) -w /opt/dagster/dagster_home/workspace.yaml --noprompt

# The run the schedule starts at 06:30, started once by hand for one day - the
# same as "Materialize all" on the job in the UI. The daemon executes it; follow
# it in the UI or with `make dagster-status`. "Today" is the pipeline's day
# (Europe/Zurich, deng.clock), not the machine's.
dagster-cloud-run: docker-ready  ## The cloud job once through Dagster: make dagster-cloud-run [DATE=2026-12-04], default today
	docker compose exec dagster-webserver dagster job backfill -j cloud_daily_pipeline \
		--partitions $(or $(DATE),$$(TZ=Europe/Zurich date +%F)) \
		-w /opt/dagster/dagster_home/workspace.yaml --noprompt

# `dagster run list` prints no status, so the runs come from the instance itself.
dagster-status:  ## Dagster's running schedules and its five newest runs with their status
	docker compose exec dagster-webserver dagster schedule list --running \
		-w /opt/dagster/dagster_home/workspace.yaml
	docker compose exec dagster-webserver python -c "from dagster import DagsterInstance as I; \
[print(r.run_id[:8], r.job_name, r.tags.get('dagster/partition', '-'), r.status.value) \
for r in I.get().get_runs(limit=5)]"

# --- Consumers of the data product -------------------------------------------

# `pip install -e` (editable): the package points at src/, so code changes take
# effect without reinstalling. The extras in [...] come from pyproject.toml.
setup-app:  ## Install the extras for Streamlit and Jupyter
	$(VENV)/bin/pip install -c constraints.txt -e ".[dev,app,notebook]"

app:  ## Start the Streamlit viewer (reads curated tables only)
	$(PY) -m streamlit run app/streamlit_app.py

notebook:  ## Start JupyterLab with the project environment
	$(PY) -m jupyterlab --notebook-dir=notebooks

clean:  ## Remove the virtualenv and caches (keeps .env and data/)
	rm -rf $(VENV) .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +

# --- Cloud path: Terraform, the data lake, BigQuery (final milestone) ----------
#
# Two ways to run it, the same commands underneath (python -m deng.cloud):
#   * Google Cloud:  make tf-apply, paste `make tf-output` into .env, then
#                    make cloud-init && make cloud-run-samples && make cloud-verify
#   * no account:    make cloud-demo - the same against local emulators

TF := terraform -chdir=terraform
# The emulators of `make cloud-emulators`, seen from this machine. Set per
# command, so they override whatever .env says about a real project.
EMULATED := STORAGE_EMULATOR_HOST=http://localhost:$${GCS_EMULATOR_PORT:-4443} \
	BIGQUERY_EMULATOR_HOST=http://localhost:$${BIGQUERY_EMULATOR_PORT:-9050} \
	GCP_PROJECT_ID=deng-local GCS_RAW_BUCKET=deng-local-lake BIGQUERY_DATASET_PREFIX=cl_intelligence

setup-cloud:  ## Install the cloud extra (Cloud Storage + BigQuery clients) into .venv
	$(VENV)/bin/pip install -c constraints.txt -e ".[dev,cloud]"

tf-init:  ## terraform init (provider build pinned by terraform/.terraform.lock.hcl)
	$(TF) init

tf-validate:  ## terraform fmt -check and validate - no cloud access needed
	$(TF) fmt -check -recursive
	$(TF) init -backend=false -input=false >/dev/null
	$(TF) validate

tf-plan:  ## Show what terraform would create or change (needs terraform/terraform.tfvars)
	$(TF) plan

tf-apply:  ## Create the bucket, the four datasets, the service account and its IAM
	$(TF) apply

tf-output:  ## Bucket, datasets, service account - and the lines to paste into .env
	$(TF) output
	@echo ""
	@$(TF) output -raw env

tf-destroy:  ## Remove the infrastructure again
	$(TF) destroy

cloud-init:  ## Create the BigQuery tables and views (idempotent)
	$(PY) -m deng.cloud init

cloud-ingest:  ## Ask every source, write every answer to the lake bucket (needs the API key)
	$(PY) -m deng.cloud ingest

cloud-load:  ## Load today's lake objects into the BigQuery raw tables
	$(PY) -m deng.cloud load

cloud-transform:  ## raw -> staging -> curated in BigQuery
	$(PY) -m deng.cloud transform

cloud-dq:  ## The data-quality checks against BigQuery
	$(PY) -m deng.cloud dq

cloud-run:  ## Daily sequence in the cloud: sources -> lake -> raw -> curated -> checks
	$(PY) -m deng.cloud run

cloud-run-samples:  ## The same from the committed samples (no API key needed)
	FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.cloud init
	FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.cloud run --from-samples

cloud-backfill:  ## Ingest, load, transform a range: make cloud-backfill FROM=2026-12-01 TO=2026-12-03
	$(PY) -m deng.cloud backfill --from $(FROM) --to $(TO)

cloud-verify:  ## The verification queries against BigQuery
	$(PY) -m deng.cloud verify

# Waits until both answer, so the next command cannot race their start-up.
cloud-emulators: docker-ready  ## Start local stand-ins for Cloud Storage and BigQuery
	docker compose --profile cloud-emulators up -d gcs-emulator bigquery-emulator
	@echo "waiting for the emulators..."
	@for i in $$(seq 1 45); do \
		$(PY) -c "import urllib.request as u; \
u.urlopen('http://localhost:$${GCS_EMULATOR_PORT:-4443}/storage/v1/b', timeout=2); \
u.urlopen('http://localhost:$${BIGQUERY_EMULATOR_PORT:-9050}/bigquery/v2/projects/deng-local/datasets', timeout=2)" \
		2>/dev/null && { echo "Cloud Storage and BigQuery emulators are up."; exit 0; }; \
		sleep 2; \
	done; echo "the emulators did not answer - docker compose logs gcs-emulator bigquery-emulator"; exit 1

# They keep everything in memory: stopping them is forgetting the demo data.
cloud-emulators-down:  ## Stop the emulators
	docker compose --profile cloud-emulators stop gcs-emulator bigquery-emulator

cloud-demo: cloud-emulators  ## The whole cloud path without a Google account: init, sample run, verify
	$(EMULATED) FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.cloud init
	$(EMULATED) FOOTBALL_DATA_COMPETITIONS=CL $(PY) -m deng.cloud run --from-samples
	$(EMULATED) $(PY) -m deng.cloud verify

test-cloud:  ## Integration tests of the cloud path against the emulators (make cloud-emulators first)
	$(PY) -m pytest -v -m cloud_emulator

# Dagster in Docker against the emulators: the cloud job replays the samples.
cloud-orchestrator-demo: cloud-emulators  ## Dagster with its cloud job pointed at the emulators
	COMPOSE_STORAGE_EMULATOR_HOST=http://gcs-emulator:4443 \
	COMPOSE_BIGQUERY_EMULATOR_HOST=http://bigquery-emulator:9050 \
	GCP_PROJECT_ID=deng-local GCS_RAW_BUCKET=deng-local-lake INGEST_SOURCE=samples \
	FOOTBALL_DATA_COMPETITIONS=CL \
		docker compose up -d --build postgres dagster-webserver dagster-daemon
	@echo "Dagster UI: http://localhost:$${DAGSTER_PORT:-3000} - Jobs -> cloud_daily_pipeline,"
	@echo "materialize the partition 2026-09-23 (the samples' day)."

# --- Portable model-training dataset ----------------------------------------
.PHONY: export dataset
export:  ## Export one row per match + dictionary, coverage and manifest to data/processed/
	$(PY) -m deng.pipeline export

dataset: init  ## Load 8 leagues and 2023-2025 history, transform, check, then export
	FOOTBALL_DATA_COMPETITIONS=CL,PL,BL1,PD,SA,FL1,DED,PPL FOOTBALL_DATA_SEASONS=2023,2024,2025 $(PY) -m deng.pipeline ingest --only football
	$(PY) -m deng.pipeline transform
	$(PY) -m deng.pipeline dq
	$(PY) -m deng.pipeline export
