-- dim_venue from staging.venues. Local twin: sql/transform/320_dim_venue.sql.
-- Keyed by the home club: in the league phase every match is played at the
-- home club's venue.
DELETE FROM {{ curated }}.dim_venue WHERE TRUE;

INSERT INTO {{ curated }}.dim_venue (
    team_id, venue_name, api_venue_name, latitude, longitude, timezone,
    coordinates_status, osm_reference, updated_at
)
SELECT
    v.team_id,
    v.osm_name,
    v.api_venue,
    v.latitude,
    v.longitude,
    v.timezone,
    v.status,
    IF(v.osm_id IS NOT NULL, CONCAT(v.osm_type, '/', CAST(v.osm_id AS STRING)), NULL),
    CURRENT_TIMESTAMP()
FROM {{ staging }}.venues AS v
WHERE v.team_id IN (SELECT team_id FROM {{ curated }}.dim_team);
