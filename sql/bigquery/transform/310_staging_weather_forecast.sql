-- staging.weather_forecast: Open-Meteo's columnar answer - one array per
-- variable, aligned by position with `time` - as one row per venue and hour.
-- Local twin: sql/transform/310_staging_weather_forecast.sql.
--
-- A history table: every stored day's forecast stays, so "the forecast as it
-- was fetched up to day D" remains answerable. Only answers requested in GMT
-- are used: their hours are UTC and compare with the UTC kick-off directly.
DELETE FROM {{ staging }}.weather_forecast WHERE TRUE;

INSERT INTO {{ staging }}.weather_forecast (
    venue_team_id, forecast_hour_utc, ingestion_date, fetched_at, temperature_c,
    precipitation_mm, precipitation_probability, wind_speed_kmh, weather_code, loaded_at
)
WITH answers AS (
    -- The newest answer per venue and day (one by construction of the lake
    -- key; the ROW_NUMBER makes it independent of that).
    SELECT venue_team_id, ingestion_date, ingested_at, payload
    FROM {{ raw }}.open_meteo
    WHERE JSON_VALUE(payload, '$.timezone') = 'GMT'
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY venue_team_id, ingestion_date ORDER BY ingested_at DESC
    ) = 1
),
hours AS (
    SELECT a.venue_team_id, a.ingestion_date, a.ingested_at, a.payload, pos,
           JSON_VALUE(hour_json) AS hour_text
    FROM answers AS a,
         UNNEST(JSON_QUERY_ARRAY(a.payload, '$.hourly.time')) AS hour_json WITH OFFSET AS pos
)
SELECT
    venue_team_id,
    -- "2026-09-21T18:00", no zone: UTC because the request said timezone=GMT.
    TIMESTAMP(PARSE_DATETIME('%Y-%m-%dT%H:%M', hour_text), 'UTC'),
    ingestion_date,
    ingested_at,
    CAST(JSON_VALUE(JSON_QUERY_ARRAY(payload, '$.hourly.temperature_2m')[SAFE_OFFSET(pos)]) AS NUMERIC),
    CAST(JSON_VALUE(JSON_QUERY_ARRAY(payload, '$.hourly.precipitation')[SAFE_OFFSET(pos)]) AS NUMERIC),
    CAST(JSON_VALUE(JSON_QUERY_ARRAY(payload, '$.hourly.precipitation_probability')[SAFE_OFFSET(pos)]) AS INT64),
    CAST(JSON_VALUE(JSON_QUERY_ARRAY(payload, '$.hourly.wind_speed_10m')[SAFE_OFFSET(pos)]) AS NUMERIC),
    CAST(JSON_VALUE(JSON_QUERY_ARRAY(payload, '$.hourly.weather_code')[SAFE_OFFSET(pos)]) AS INT64),
    CURRENT_TIMESTAMP()
FROM hours;
