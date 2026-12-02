-- fact_bookmaker_odds: one row per odds change, per match, bookmaker and market.
-- Local twin: sql/transform/420_fact_bookmaker_odds.sql.
--
-- A "change" is a distinct (source timestamp, home, draw, away) quote. Fetches
-- that show the same quote again only widen its [first_seen_at, last_seen_at]
-- window; a new quote adds a row.
--
-- Fair probabilities remove the bookmaker's margin from the three prices of the
-- same bookmaker at the same moment: p_i = (1/price_i) / sum(1/price). Mixing
-- bookmakers or moments would produce probabilities that never existed. A
-- quote with fewer than three outcomes gets none, and is_complete = false.
-- Only events resolved to a fixture (staging.odds_event_match) arrive here.
DELETE FROM {{ curated }}.fact_bookmaker_odds WHERE TRUE;

INSERT INTO {{ curated }}.fact_bookmaker_odds (
    odds_id, match_id, match_date, bookmaker_key, bookmaker_title, market_key,
    source_updated_at, first_seen_at, last_seen_at, home_price, draw_price, away_price,
    is_complete, overround, home_prob_fair, draw_prob_fair, away_prob_fair, updated_at
)
WITH quotes AS (
    SELECT fetched_at, event_id, bookmaker_key, bookmaker_title, market_key, source_updated_at,
           MAX(IF(outcome_role = 'HOME', price, NULL)) AS home_price,
           MAX(IF(outcome_role = 'DRAW', price, NULL)) AS draw_price,
           MAX(IF(outcome_role = 'AWAY', price, NULL)) AS away_price
    FROM {{ staging }}.bookmaker_odds
    GROUP BY fetched_at, event_id, bookmaker_key, bookmaker_title, market_key, source_updated_at
),
changes AS (
    SELECT x.match_id, m.match_date, q.bookmaker_key, q.market_key, q.source_updated_at,
           q.home_price, q.draw_price, q.away_price,
           MIN(q.fetched_at) AS first_seen_at,
           MAX(q.fetched_at) AS last_seen_at,
           ARRAY_AGG(q.bookmaker_title ORDER BY q.fetched_at DESC LIMIT 1)[OFFSET(0)] AS bookmaker_title
    FROM quotes AS q
    JOIN {{ staging }}.odds_event_match AS x
      ON x.event_id = q.event_id AND x.match_id IS NOT NULL
    JOIN {{ curated }}.fact_match AS m ON m.match_id = x.match_id
    GROUP BY x.match_id, m.match_date, q.bookmaker_key, q.market_key, q.source_updated_at,
             q.home_price, q.draw_price, q.away_price
),
priced AS (
    SELECT c.*,
           c.home_price IS NOT NULL AND c.draw_price IS NOT NULL AND c.away_price IS NOT NULL
               AS is_complete,
           -- BIGNUMERIC: the margin arithmetic in exact decimals, like PostgreSQL's numeric.
           1 / CAST(c.home_price AS BIGNUMERIC)
             + 1 / CAST(c.draw_price AS BIGNUMERIC)
             + 1 / CAST(c.away_price AS BIGNUMERIC) AS implied_total
    FROM changes AS c
)
SELECT
    -- A stable key from the change's identity (PostgreSQL uses a sequence).
    FARM_FINGERPRINT(CONCAT(
        CAST(p.match_id AS STRING), '|', p.bookmaker_key, '|', p.market_key, '|',
        CAST(p.source_updated_at AS STRING), '|', IFNULL(CAST(p.home_price AS STRING), '-'), '|',
        IFNULL(CAST(p.draw_price AS STRING), '-'), '|', IFNULL(CAST(p.away_price AS STRING), '-')
    )),
    p.match_id, p.match_date, p.bookmaker_key, p.bookmaker_title, p.market_key,
    p.source_updated_at, p.first_seen_at, p.last_seen_at,
    p.home_price, p.draw_price, p.away_price,
    p.is_complete,
    CAST(ROUND(p.implied_total - 1, 5) AS NUMERIC),
    CAST(ROUND((1 / CAST(p.home_price AS BIGNUMERIC)) / p.implied_total, 5) AS NUMERIC),
    CAST(ROUND((1 / CAST(p.draw_price AS BIGNUMERIC)) / p.implied_total, 5) AS NUMERIC),
    CAST(ROUND((1 / CAST(p.away_price AS BIGNUMERIC)) / p.implied_total, 5) AS NUMERIC),
    CURRENT_TIMESTAMP()
FROM priced AS p;
