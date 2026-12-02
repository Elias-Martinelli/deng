-- staging.teams: one typed row per club, from the newest teams answer.
-- Local twin: sql/transform/111_staging_teams.sql.
--
-- A club that played several seasons appears in several answers; the current
-- season's answer wins (its name and venue are today's), then the newest day.
DELETE FROM {{ staging }}.teams WHERE TRUE;

INSERT INTO {{ staging }}.teams (
    team_id, name, short_name, tla, crest_url, founded, club_colors, venue, website,
    area_name, competitions, ingestion_date, loaded_at
)
WITH answers AS (
    -- A competition's teams list ...
    SELECT r.ingestion_date, r.ingested_at,
           JSON_VALUE(r.request_params, '$.season') IS NULL AS is_current_season,
           t AS team
    FROM {{ raw }}.football_data AS r,
         UNNEST(JSON_QUERY_ARRAY(r.payload, '$.teams')) AS t
    WHERE r.endpoint LIKE '%/teams'
    UNION ALL
    -- ... or one club's own answer (teams/{id}, FOOTBALL_DATA_TEAM_DETAILS).
    SELECT r.ingestion_date, r.ingested_at, TRUE, r.payload
    FROM {{ raw }}.football_data AS r
    WHERE STARTS_WITH(r.endpoint, 'teams/')
),
typed AS (
    SELECT
        CAST(JSON_VALUE(team, '$.id') AS INT64)        AS team_id,
        JSON_VALUE(team, '$.name')                     AS name,
        JSON_VALUE(team, '$.shortName')                AS short_name,
        JSON_VALUE(team, '$.tla')                      AS tla,
        JSON_VALUE(team, '$.crest')                    AS crest_url,
        CAST(JSON_VALUE(team, '$.founded') AS INT64)   AS founded,
        JSON_VALUE(team, '$.clubColors')               AS club_colors,
        JSON_VALUE(team, '$.venue')                    AS venue,
        JSON_VALUE(team, '$.website')                  AS website,
        JSON_VALUE(team, '$.area.name')                AS area_name,
        -- The competitions the club plays in our API tier, sorted so the same
        -- set always compares equal; an empty array instead of NULL for none.
        ARRAY(
            SELECT JSON_VALUE(c, '$.code')
            FROM UNNEST(JSON_QUERY_ARRAY(team, '$.runningCompetitions')) AS c
            WHERE JSON_VALUE(c, '$.code') IS NOT NULL
            ORDER BY 1
        )                                              AS competitions,
        is_current_season,
        ingestion_date,
        ingested_at
    FROM answers
    WHERE JSON_VALUE(team, '$.id') IS NOT NULL
),
newest AS (
    SELECT *
    FROM typed
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY team_id
        ORDER BY is_current_season DESC, ingestion_date DESC, ingested_at DESC
    ) = 1
)
SELECT team_id, name, short_name, tla, crest_url, founded, club_colors, venue, website,
       area_name, competitions, ingestion_date, CURRENT_TIMESTAMP()
FROM newest;
