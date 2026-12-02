-- dim_date: one row per calendar day of every year that has a match (new in
-- the cloud warehouse, backlog 6.6).
--
-- The date dimension of the star: match_date, as_of_date and snapshot_date
-- all join to it, so "weekend matches", "matches per ISO week" or "training
-- rows of the 2025/26 season" are a join instead of date arithmetic repeated
-- in every query. Built from staging.matches so it always covers the data.
DELETE FROM {{ curated }}.dim_date WHERE TRUE;

INSERT INTO {{ curated }}.dim_date (
    date_day, year, quarter, month, month_name, day_of_month, iso_year, iso_week,
    day_of_week, day_name, is_weekend, season_label, match_count
)
WITH bounds AS (
    -- Whole years, so a snapshot or forecast date between two matches is covered.
    SELECT DATE_TRUNC(MIN(match_date), YEAR) AS first_day,
           LAST_DAY(MAX(match_date), YEAR)   AS last_day
    FROM {{ staging }}.matches
),
days AS (
    SELECT day
    FROM bounds, UNNEST(GENERATE_DATE_ARRAY(bounds.first_day, bounds.last_day)) AS day
),
matches_per_day AS (
    SELECT match_date, COUNT(*) AS match_count
    FROM {{ staging }}.matches
    GROUP BY match_date
)
SELECT
    d.day,
    EXTRACT(YEAR FROM d.day),
    EXTRACT(QUARTER FROM d.day),
    EXTRACT(MONTH FROM d.day),
    FORMAT_DATE('%B', d.day),
    EXTRACT(DAY FROM d.day),
    EXTRACT(ISOYEAR FROM d.day),
    EXTRACT(ISOWEEK FROM d.day),
    -- ISO weekday, Monday = 1 ... Sunday = 7 (BigQuery's DAYOFWEEK starts on Sunday).
    MOD(EXTRACT(DAYOFWEEK FROM d.day) + 5, 7) + 1,
    FORMAT_DATE('%A', d.day),
    EXTRACT(DAYOFWEEK FROM d.day) IN (1, 7),
    -- A European season runs July to June: 12 September 2026 belongs to 2026/27.
    CONCAT(
        CAST(season_start AS STRING), '/',
        LPAD(CAST(MOD(season_start + 1, 100) AS STRING), 2, '0')
    ),
    IFNULL(c.match_count, 0)
FROM (
    SELECT day,
           IF(EXTRACT(MONTH FROM day) >= 7, EXTRACT(YEAR FROM day), EXTRACT(YEAR FROM day) - 1)
               AS season_start
    FROM days
) AS d
LEFT JOIN matches_per_day AS c ON c.match_date = d.day;
