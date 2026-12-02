-- staging.bookmaker_odds: every stored fetch of The Odds API as one row per
-- quoted outcome. Local twin: sql/transform/410_staging_bookmaker_odds.sql.
--
-- Only the h2h market (1X2, regular time incl. stoppage time). An outcome is
-- HOME or AWAY when its name equals the event's team name exactly, DRAW when
-- it is called "Draw"; anything else is dropped, which leaves that bookmaker's
-- quote incomplete - and incomplete is flagged downstream, never filled in.
DELETE FROM {{ staging }}.bookmaker_odds WHERE TRUE;

INSERT INTO {{ staging }}.bookmaker_odds (
    fetch_key, request_key, source, fetched_at, event_id, commence_time,
    home_team_name, away_team_name, bookmaker_key, bookmaker_title, market_key,
    source_updated_at, outcome_role, outcome_name, price, loaded_at
)
WITH quoted AS (
    SELECT
        r.fetch_key,
        r.request_key,
        r.source,
        r.ingested_at                                         AS fetched_at,
        JSON_VALUE(e, '$.id')                                 AS event_id,
        TIMESTAMP(JSON_VALUE(e, '$.commence_time'))           AS commence_time,
        JSON_VALUE(e, '$.home_team')                          AS home_team_name,
        JSON_VALUE(e, '$.away_team')                          AS away_team_name,
        JSON_VALUE(b, '$.key')                                AS bookmaker_key,
        COALESCE(JSON_VALUE(b, '$.title'), JSON_VALUE(b, '$.key')) AS bookmaker_title,
        JSON_VALUE(mk, '$.key')                               AS market_key,
        -- The market's own timestamp when present, else the bookmaker's; the
        -- fetch time only as a last resort, so the row is never lost.
        COALESCE(
            TIMESTAMP(JSON_VALUE(mk, '$.last_update')),
            TIMESTAMP(JSON_VALUE(b, '$.last_update')),
            r.ingested_at
        )                                                     AS source_updated_at,
        CASE
            WHEN JSON_VALUE(o, '$.name') = JSON_VALUE(e, '$.home_team') THEN 'HOME'
            WHEN JSON_VALUE(o, '$.name') = JSON_VALUE(e, '$.away_team') THEN 'AWAY'
            WHEN LOWER(JSON_VALUE(o, '$.name')) = 'draw' THEN 'DRAW'
        END                                                   AS outcome_role,
        JSON_VALUE(o, '$.name')                               AS outcome_name,
        CAST(JSON_VALUE(o, '$.price') AS NUMERIC)             AS price
    FROM {{ raw }}.odds_api AS r,
         UNNEST(JSON_QUERY_ARRAY(r.payload)) AS e,
         UNNEST(JSON_QUERY_ARRAY(e, '$.bookmakers')) AS b,
         UNNEST(JSON_QUERY_ARRAY(b, '$.markets')) AS mk,
         UNNEST(JSON_QUERY_ARRAY(mk, '$.outcomes')) AS o
    WHERE JSON_VALUE(mk, '$.key') = 'h2h'
),
kept AS (
    SELECT *
    FROM quoted
    WHERE outcome_role IS NOT NULL
      AND event_id IS NOT NULL
      AND commence_time IS NOT NULL
      AND price >= 1
    -- The same outcome twice in one fetch (never observed) keeps one.
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY fetch_key, event_id, bookmaker_key, market_key, outcome_role
        ORDER BY outcome_name
    ) = 1
)
SELECT fetch_key, request_key, source, fetched_at, event_id, commence_time,
       home_team_name, away_team_name, bookmaker_key, bookmaker_title, market_key,
       source_updated_at, outcome_role, outcome_name, price, CURRENT_TIMESTAMP()
FROM kept;
