-- staging.venues from the stored OpenStreetMap answers - the newest per club.
-- Local twin: sql/transform/305_staging_venues.sql.
--
-- Both spellings of a stadium stay side by side: ours from OpenStreetMap
-- (osm_name), the football API's (api_venue, from staging.teams).
DELETE FROM {{ staging }}.venues WHERE TRUE;

INSERT INTO {{ staging }}.venues (
    team_id, team_name, api_venue, osm_name, latitude, longitude, timezone,
    osm_type, osm_id, status, note
)
WITH newest AS (
    SELECT *
    FROM {{ raw }}.osm_venues
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY team_id ORDER BY ingestion_date DESC, ingested_at DESC
    ) = 1
)
SELECT
    v.team_id,
    t.name,
    t.venue,
    JSON_VALUE(v.payload, '$.name'),
    CAST(ROUND(CAST(JSON_VALUE(v.payload, '$.lat') AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(JSON_VALUE(v.payload, '$.lon') AS BIGNUMERIC), 5) AS NUMERIC),
    v.timezone,
    JSON_VALUE(v.payload, '$.osm_type'),
    -- Through FLOAT64: OpenStreetMap ids exceed a million, and the emulator
    -- prints such JSON numbers as 3.869991e+06. Exact below 2^53, which they are.
    CAST(CAST(JSON_VALUE(v.payload, '$.osm_id') AS FLOAT64) AS INT64),
    v.review_status,
    v.review_note
FROM newest AS v
JOIN {{ staging }}.teams AS t ON t.team_id = v.team_id;
