-- staging.standings: one row per team, season and ingestion date.
-- Local twin: sql/transform/112_staging_standings.sql.
--
-- A history table: every day's league table is kept, which turns the standings
-- into a time series ("position on 20 October"). Rebuilt from every stored
-- standings answer; the league phase has one TOTAL table, the older group
-- format one per group - iterating over all of them covers both.
DELETE FROM {{ staging }}.standings WHERE TRUE;

INSERT INTO {{ staging }}.standings (
    season_id, team_id, position, played_games, won, draw, lost, points,
    goals_for, goals_against, goal_difference, ingestion_date, loaded_at
)
WITH entries AS (
    -- Two levels of nesting: standings[] (one per group or phase) -> table[] (rows).
    SELECT
        CAST(JSON_VALUE(r.payload, '$.season.id') AS INT64)    AS season_id,
        CAST(JSON_VALUE(entry, '$.team.id') AS INT64)          AS team_id,
        CAST(JSON_VALUE(entry, '$.position') AS INT64)         AS position,
        CAST(JSON_VALUE(entry, '$.playedGames') AS INT64)      AS played_games,
        CAST(JSON_VALUE(entry, '$.won') AS INT64)              AS won,
        CAST(JSON_VALUE(entry, '$.draw') AS INT64)             AS draw,
        CAST(JSON_VALUE(entry, '$.lost') AS INT64)             AS lost,
        CAST(JSON_VALUE(entry, '$.points') AS INT64)           AS points,
        CAST(JSON_VALUE(entry, '$.goalsFor') AS INT64)         AS goals_for,
        CAST(JSON_VALUE(entry, '$.goalsAgainst') AS INT64)     AS goals_against,
        CAST(JSON_VALUE(entry, '$.goalDifference') AS INT64)   AS goal_difference,
        r.ingestion_date,
        r.ingested_at
    FROM {{ raw }}.football_data AS r,
         UNNEST(JSON_QUERY_ARRAY(r.payload, '$.standings')) AS grp,
         UNNEST(JSON_QUERY_ARRAY(grp, '$.table')) AS entry
    WHERE r.endpoint LIKE '%/standings'
      AND JSON_VALUE(grp, '$.type') = 'TOTAL'
      AND JSON_VALUE(entry, '$.team.id') IS NOT NULL
),
newest AS (
    SELECT *
    FROM entries
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY season_id, team_id, ingestion_date ORDER BY ingested_at DESC
    ) = 1
)
SELECT season_id, team_id, position, played_games, won, draw, lost, points,
       goals_for, goals_against, goal_difference, ingestion_date, CURRENT_TIMESTAMP()
FROM newest;
