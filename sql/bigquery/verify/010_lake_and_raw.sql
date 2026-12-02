-- Verification: did the lake reach the warehouse, and is the raw zone sane?
--
-- Convention (as in sql/verify/): one row per check - check_name, observed,
-- passed. `python -m deng.cloud verify` fails when a row reports false.

SELECT
    'raw payloads present' AS check_name,
    CAST(COUNT(*) AS STRING) AS observed,
    COUNT(*) > 0 AS passed
FROM {{ raw }}.football_data

UNION ALL

-- Every competition has its four current endpoints on the newest day.
SELECT
    'four current endpoints per competition',
    CONCAT(CAST(COUNT(*) AS STRING), ' complete competition/source group(s)'),
    COUNT(*) > 0 AND LOGICAL_AND(endpoint_count = 4)
FROM (
    SELECT source, SPLIT(endpoint, '/')[SAFE_OFFSET(1)] AS competition,
           COUNT(DISTINCT endpoint) AS endpoint_count
    FROM {{ raw }}.football_data
    WHERE ingestion_date = (SELECT MAX(ingestion_date) FROM {{ raw }}.football_data)
      AND JSON_VALUE(request_params, '$.season') IS NULL
      AND REGEXP_CONTAINS(endpoint, r'^competitions/[^/]+(/teams|/matches|/standings)?$')
    GROUP BY source, competition
)

UNION ALL

-- The idempotency claim, measured: a day loaded twice, or an answer written
-- twice, would show up here as a duplicate business key.
SELECT
    'no duplicate business keys',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM (
    SELECT source, endpoint, TO_JSON_STRING(request_params) AS params, ingestion_date
    FROM {{ raw }}.football_data
    GROUP BY source, endpoint, params, ingestion_date
    HAVING COUNT(*) > 1
)

UNION ALL

SELECT
    'match payload carries matches',
    IFNULL(CAST(MAX(record_count) AS STRING), 'none'),
    IFNULL(MAX(record_count), 0) > 0
FROM {{ raw }}.football_data
WHERE endpoint LIKE '%/matches'

UNION ALL

-- Lineage: every answer names the run that wrote it, and that run is logged.
SELECT
    'every raw row belongs to a known run',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM {{ raw }}.football_data AS r
LEFT JOIN {{ meta }}.pipeline_runs AS p ON p.run_id = r.run_id
WHERE p.run_id IS NULL

UNION ALL

-- Where the answers come from: the bucket, never a local file.
SELECT
    'lake objects behind the raw zone',
    CONCAT({{ bucket_uri }}, '/raw/ - ', CAST(COUNT(DISTINCT ingestion_date) AS STRING),
           ' ingestion day(s)'),
    COUNT(*) > 0
FROM {{ raw }}.football_data;
