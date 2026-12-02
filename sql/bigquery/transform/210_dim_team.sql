-- dim_team from staging.teams. Local twin: sql/transform/210_dim_team.sql.
--
-- has_domestic_coverage: whether the club also plays in a domestic league of
-- the free tier (PL England, PD Spain, BL1 Germany, SA Italy, FL1 France,
-- DED Netherlands, PPL Portugal, ELC English Championship, BSA Brazil).
-- Descriptive only. A dimension holds the current description of each team;
-- the use case needs no history of names or venues (no slowly changing dimension).
DELETE FROM {{ curated }}.dim_team WHERE TRUE;

INSERT INTO {{ curated }}.dim_team (
    team_id, name, short_name, tla, country, venue, crest_url, competitions,
    has_domestic_coverage, updated_at
)
SELECT
    team_id,
    name,
    COALESCE(short_name, name),   -- a label is needed even when shortName is missing
    tla,
    area_name,
    venue,
    crest_url,
    competitions,
    EXISTS (
        SELECT 1
        FROM UNNEST(competitions) AS code
        WHERE code IN ('PL', 'PD', 'BL1', 'SA', 'FL1', 'DED', 'PPL', 'ELC', 'BSA')
    ),
    CURRENT_TIMESTAMP()
FROM {{ staging }}.teams;
