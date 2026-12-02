-- Verification: the curated model, the forecast and the bookmaker odds.
-- Every odds check also passes on an empty odds zone - the source is optional.

SELECT
    'facts and dimensions populated' AS check_name,
    CONCAT(CAST((SELECT COUNT(*) FROM {{ curated }}.fact_match) AS STRING), ' matches, ',
           CAST((SELECT COUNT(*) FROM {{ curated }}.dim_team) AS STRING), ' teams, ',
           CAST((SELECT COUNT(*) FROM {{ curated }}.dim_date) AS STRING), ' days') AS observed,
    (SELECT COUNT(*) FROM {{ curated }}.fact_match) > 0
        AND (SELECT COUNT(*) FROM {{ curated }}.dim_date) > 0 AS passed

UNION ALL

SELECT
    'model forecast for every match',
    CONCAT(CAST(COUNT(*) AS STRING), ' match(es) without one'),
    COUNT(*) = 0
FROM {{ curated }}.fact_match
WHERE match_id NOT IN (SELECT match_id FROM {{ curated }}.match_prediction_latest)

UNION ALL

-- The key is never stored: neither in the URL nor in the parameters.
SELECT
    'no API key in the raw zone',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM {{ raw }}.odds_api
WHERE LOWER(request_url) LIKE '%apikey=%' OR JSON_VALUE(request_params, '$.apiKey') IS NOT NULL

UNION ALL

SELECT
    'every fetch is staged',
    CONCAT(CAST(COUNT(*) AS STRING), ' fetch(es) not staged'),
    COUNT(*) = 0
FROM {{ raw }}.odds_api
WHERE event_count > 0
  AND fetch_key NOT IN (SELECT fetch_key FROM {{ staging }}.bookmaker_odds)

UNION ALL

SELECT
    'bookmaker events resolved to fixtures',
    CONCAT(CAST(COUNTIF(match_id IS NOT NULL) AS STRING), ' of ', CAST(COUNT(*) AS STRING)),
    COUNTIF(match_id IS NULL) = 0
FROM {{ staging }}.odds_event_match

UNION ALL

SELECT
    'fair probabilities add up per bookmaker quote',
    CAST(COUNT(*) AS STRING),
    COUNT(*) = 0
FROM {{ curated }}.fact_bookmaker_odds
WHERE is_complete AND ABS(home_prob_fair + draw_prob_fair + away_prob_fair - 1) >= 0.001;
