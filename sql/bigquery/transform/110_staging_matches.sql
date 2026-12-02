-- staging.matches: one typed row per match - the newest version any stored
-- football answer holds. Local twin: sql/transform/110_staging_matches.sql.
--
-- The pattern of every file in this folder: it owns one table (or one date
-- partition of one table), deletes that slice and inserts it again, and the
-- runner wraps a whole chain of files into one transaction
-- (deng.cloud.warehouse). A failure anywhere rolls the chain back; the
-- previous data product stays as it was.
--
-- Rebuilt from the whole raw zone rather than upserted for one date: a rerun
-- of any date gives the same table, and a backfill of an old date can never
-- roll it back to older knowledge - the local upsert needs a "newer only"
-- guard for that, a rebuild needs none. "Newest" = the latest ingestion date,
-- then the source's lastUpdated, then the receipt time.
DELETE FROM {{ staging }}.matches WHERE TRUE;

INSERT INTO {{ staging }}.matches (
    match_id, season_id, competition_code, utc_kickoff, match_date, status, stage, matchday,
    home_team_id, away_team_id, home_goals, away_goals, home_goals_ht, away_goals_ht,
    home_goals_90min, away_goals_90min, winner, duration, last_updated, ingestion_date,
    loaded_at
)
WITH unpacked AS (
    -- Every match in every fixture list: the current season's daily answer and
    -- each past season's answer (`?season=2023`) alike.
    SELECT
        CAST(JSON_VALUE(m, '$.id') AS INT64)                      AS match_id,
        CAST(JSON_VALUE(m, '$.season.id') AS INT64)               AS season_id,
        JSON_VALUE(m, '$.competition.code')                       AS competition_code,
        TIMESTAMP(JSON_VALUE(m, '$.utcDate'))                     AS utc_kickoff,
        JSON_VALUE(m, '$.status')                                 AS status,
        JSON_VALUE(m, '$.stage')                                  AS stage,
        CAST(JSON_VALUE(m, '$.matchday') AS INT64)                AS matchday,
        CAST(JSON_VALUE(m, '$.homeTeam.id') AS INT64)             AS home_team_id,
        CAST(JSON_VALUE(m, '$.awayTeam.id') AS INT64)             AS away_team_id,
        -- NULL until the match is played: JSON null -> SQL NULL.
        CAST(JSON_VALUE(m, '$.score.fullTime.home') AS INT64)     AS home_goals,
        CAST(JSON_VALUE(m, '$.score.fullTime.away') AS INT64)     AS away_goals,
        CAST(JSON_VALUE(m, '$.score.halfTime.home') AS INT64)     AS home_goals_ht,
        CAST(JSON_VALUE(m, '$.score.halfTime.away') AS INT64)     AS away_goals_ht,
        CAST(JSON_VALUE(m, '$.score.regularTime.home') AS INT64)  AS regular_home,
        CAST(JSON_VALUE(m, '$.score.regularTime.away') AS INT64)  AS regular_away,
        JSON_VALUE(m, '$.score.winner')                           AS winner,
        JSON_VALUE(m, '$.score.duration')                         AS duration,
        TIMESTAMP(JSON_VALUE(m, '$.lastUpdated'))                 AS last_updated,
        r.ingestion_date,
        r.ingested_at
    FROM {{ raw }}.football_data AS r,
         UNNEST(JSON_QUERY_ARRAY(r.payload, '$.matches')) AS m
    WHERE r.endpoint LIKE '%/matches'
      -- A match without both teams cannot be modelled; skipped, and the count
      -- check between staging and curated reports the gap.
      AND JSON_VALUE(m, '$.homeTeam.id') IS NOT NULL
      AND JSON_VALUE(m, '$.awayTeam.id') IS NOT NULL
),
newest AS (
    SELECT *
    FROM unpacked
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY match_id
        ORDER BY ingestion_date DESC, last_updated DESC, ingested_at DESC
    ) = 1
)
SELECT
    match_id, season_id, competition_code, utc_kickoff,
    -- The UTC calendar day, as in PostgreSQL: independent of where a job runs.
    DATE(utc_kickoff, 'UTC'),
    status, stage, matchday, home_team_id, away_team_id,
    home_goals, away_goals, home_goals_ht, away_goals_ht,
    -- fullTime can include extra time or penalties; the 90-minute label needs
    -- regularTime, which the source fills only when extra time was played.
    COALESCE(regular_home, IF(duration = 'REGULAR', home_goals, NULL)),
    COALESCE(regular_away, IF(duration = 'REGULAR', away_goals, NULL)),
    winner, duration, last_updated, ingestion_date,
    CURRENT_TIMESTAMP()
FROM newest;
