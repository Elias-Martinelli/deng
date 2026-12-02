-- fact_match_weather: for every match, the forecast for its kick-off hour - or
-- the reason there is none. Local twin: sql/transform/330_fact_match_weather.sql.
--
-- The point-in-time rule, as for the form: only a forecast *fetched before
-- kick-off* may be used. Among those the newest wins - the one closest to the
-- match. A forecast fetched after kick-off describes the weather that happened.
--
-- A current-state table, judged by the pipeline clock's day ({{ today }}): the
-- day the run executes, or the replayed day of a sample run.
DELETE FROM {{ curated }}.fact_match_weather WHERE TRUE;

INSERT INTO {{ curated }}.fact_match_weather (
    match_id, match_date, venue_team_id, weather_status, kickoff_hour_utc,
    forecast_ingestion_date, forecast_fetched_at, lead_days, temperature_c,
    precipitation_mm, precipitation_probability, wind_speed_kmh, weather_code,
    as_of_date, updated_at
)
WITH usable AS (
    SELECT m.match_id, f.ingestion_date, f.fetched_at, f.temperature_c, f.precipitation_mm,
           f.precipitation_probability, f.wind_speed_kmh, f.weather_code
    FROM {{ curated }}.fact_match AS m
    JOIN {{ staging }}.weather_forecast AS f
      ON f.venue_team_id = m.home_team_id
     -- the hour that contains the kick-off: 18:45 -> 18:00 UTC
     AND f.forecast_hour_utc = TIMESTAMP_TRUNC(m.utc_kickoff, HOUR, 'UTC')
     AND f.fetched_at < m.utc_kickoff
    -- Providers can include hours whose arrays hold only nulls.
    WHERE f.temperature_c IS NOT NULL
      AND f.ingestion_date <= {{ today }}
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY m.match_id ORDER BY f.ingestion_date DESC, f.fetched_at DESC
    ) = 1
)
SELECT
    m.match_id,
    m.match_date,
    m.home_team_id,
    CASE
        WHEN u.match_id IS NOT NULL THEN 'AVAILABLE'
        WHEN v.coordinates_status IS NULL OR v.coordinates_status != 'RESOLVED' THEN 'VENUE_UNKNOWN'
        -- beyond the 16-day horizon (today + 15) nothing can be fetched yet
        WHEN m.match_date > DATE_ADD({{ today }}, INTERVAL 15 DAY) THEN 'NOT_YET_AVAILABLE'
        -- played before any forecast was fetched: cannot be recovered afterwards
        WHEN m.match_date < {{ today }} THEN 'NOT_CAPTURED'
        -- inside the horizon, not played, but no forecast: a pipeline gap
        ELSE 'MISSING'
    END,
    TIMESTAMP_TRUNC(m.utc_kickoff, HOUR, 'UTC'),
    u.ingestion_date,
    u.fetched_at,
    DATE_DIFF(m.match_date, u.ingestion_date, DAY),
    u.temperature_c,
    u.precipitation_mm,
    u.precipitation_probability,
    u.wind_speed_kmh,
    u.weather_code,
    {{ today }},
    CURRENT_TIMESTAMP()
FROM {{ curated }}.fact_match AS m
LEFT JOIN usable AS u ON u.match_id = m.match_id
LEFT JOIN {{ curated }}.dim_venue AS v ON v.team_id = m.home_team_id;
