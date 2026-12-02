-- Verification: did the cloud pipeline run, and did it finish cleanly?
-- Reads <prefix>_meta.pipeline_runs, which every cloud step writes.

WITH newest AS (
    -- The newest finished run of every step, not just the newest row: a
    -- failed ingest followed by a successful check would otherwise hide.
    SELECT pipeline_name, status
    FROM {{ meta }}.pipeline_runs
    WHERE status != 'RUNNING'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY pipeline_name ORDER BY started_at DESC) = 1
)
SELECT
    'at least one run recorded' AS check_name,
    CAST(COUNT(*) AS STRING) AS observed,
    COUNT(*) > 0 AS passed
FROM {{ meta }}.pipeline_runs

UNION ALL

SELECT
    'newest run of every step succeeded',
    ARRAY_TO_STRING(ARRAY(
        SELECT CONCAT(pipeline_name, '=', status) FROM newest ORDER BY pipeline_name), ', '),
    COUNT(*) > 0 AND COUNTIF(status != 'SUCCESS') = 0
FROM newest

UNION ALL

-- A killed process never closes its row. No step takes an hour.
SELECT
    'no run left hanging in RUNNING for over an hour',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM {{ meta }}.pipeline_runs
WHERE status = 'RUNNING' AND started_at < TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 1 HOUR)

UNION ALL

SELECT
    'data-quality results persisted',
    CONCAT(CAST(COUNT(*) AS STRING), ' result(s), newest ',
           IFNULL(FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MAX(checked_at)), 'never')),
    COUNT(*) > 0
FROM {{ meta }}.dq_results;
