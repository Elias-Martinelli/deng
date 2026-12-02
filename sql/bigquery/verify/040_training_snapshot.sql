-- Verification: the training table - one row per upcoming match per run date,
-- features known that day, the label joined later.

SELECT
    'snapshot partitions written' AS check_name,
    CONCAT(CAST(COUNT(DISTINCT snapshot_date) AS STRING), ' day(s), ',
           CAST(COUNT(*) AS STRING), ' row(s)') AS observed,
    COUNT(*) > 0 AS passed
FROM {{ curated }}.fact_match_snapshot

UNION ALL

SELECT
    'one row per match and snapshot date',
    CAST(COUNT(*) - COUNT(DISTINCT CONCAT(CAST(snapshot_date AS STRING), '/',
                                          CAST(match_id AS STRING))) AS STRING),
    COUNT(*) = COUNT(DISTINCT CONCAT(CAST(snapshot_date AS STRING), '/', CAST(match_id AS STRING)))
FROM {{ curated }}.fact_match_snapshot

UNION ALL

SELECT
    'only matches still to come',
    CAST(COUNTIF(utc_kickoff <= snapshot_at) AS STRING),
    COUNTIF(utc_kickoff <= snapshot_at) = 0
FROM {{ curated }}.fact_match_snapshot

UNION ALL

SELECT
    'no feature fetched at or after kick-off',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM {{ curated }}.fact_match_snapshot
WHERE forecast_fetched_at >= utc_kickoff OR odds_seen_at >= utc_kickoff

UNION ALL

-- Informational: labels arrive when the matches are played.
SELECT
    'training rows with a label (so far)',
    CONCAT(CAST(COUNTIF(label_available) AS STRING), ' of ', CAST(COUNT(*) AS STRING)),
    TRUE
FROM {{ curated }}.training_snapshot;
