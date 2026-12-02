-- Observability of the cloud path: the run log and the data-quality results.
-- Same grain and meaning as meta.pipeline_runs / meta.dq_results in PostgreSQL
-- (sql/schema/002_meta_tables.sql), so "did yesterday's run succeed, and was
-- its data good?" is a query in BigQuery too.

CREATE TABLE IF NOT EXISTS {{ meta }}.pipeline_runs (
    run_id          STRING    NOT NULL,
    pipeline_name   STRING    NOT NULL,
    logical_date    DATE      NOT NULL,
    started_at      TIMESTAMP NOT NULL,
    finished_at     TIMESTAMP,
    status          STRING    NOT NULL,
    rows_extracted  INT64,
    rows_loaded     INT64,
    rows_updated    INT64,
    error_message   STRING
)
PARTITION BY logical_date
CLUSTER BY pipeline_name, status
OPTIONS (description = 'Grain: one run of one pipeline step for one logical date. Inserted as RUNNING before the step works, closed as SUCCESS or FAILED with the error text.');

CREATE TABLE IF NOT EXISTS {{ meta }}.dq_results (
    run_id      STRING,
    checked_at  TIMESTAMP NOT NULL,
    check_name  STRING    NOT NULL,
    target      STRING    NOT NULL,
    severity    STRING    NOT NULL,
    passed      BOOL      NOT NULL,
    observed    STRING,
    details     STRING
)
PARTITION BY DATE(checked_at)
CLUSTER BY check_name, severity
OPTIONS (description = 'Grain: one data-quality check in one check run. All results of one run share checked_at. CRITICAL failures fail the run; WARNING failures stay visible.');
