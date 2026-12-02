-- fact_match_snapshot: one row per upcoming match per pipeline run date - the
-- training table (backlog 6.5). New in the cloud warehouse.
--
-- curated.model_features answers "what do we know about this match now?". A
-- model needs "what did we know about it N days before kick-off?", and that is
-- this table: every run adds one partition (snapshot_date = the logical date)
-- with every match that had not kicked off at the run's scheduled moment
-- ({{ snapshot_at }}, 06:00 Zurich), and only what the lake held at the end
-- of that day. `WHERE days_to_kickoff = 7` is then the training set a week out.
--
-- Point in time by construction - every input is restricted to the logical
-- date, never taken from today's current-state tables:
--   * the matches: the newest version among answers stored on or before the day
--     (staging.matches holds today's knowledge, which a past snapshot must not see);
--   * the form: matches finished in that knowledge, before the kick-off;
--   * the forecast: stored on or before the day, fetched before the kick-off;
--   * the odds: fetched by the end of the day, before the kick-off.
-- So rebuilding an old partition from the lake reproduces it exactly, and a
-- rerun of the day replaces only its own partition.
--
-- The label is deliberately not stored here: it is known only later. The view
-- curated.training_snapshot joins today's result to every snapshot row.
DELETE FROM {{ curated }}.fact_match_snapshot WHERE snapshot_date = {{ logical_date }};

INSERT INTO {{ curated }}.fact_match_snapshot (
    snapshot_date, snapshot_at, match_id, competition_code, season_id, match_date,
    utc_kickoff, days_to_kickoff, hours_to_kickoff, stage, matchday, status_as_known,
    home_team_id, away_team_id,
    home_form_matches, home_form_wins, home_form_draws, home_form_losses, home_form_points,
    home_goals_scored_last_5, home_goals_conceded_last_5, home_rest_days,
    away_form_matches, away_form_wins, away_form_draws, away_form_losses, away_form_points,
    away_goals_scored_last_5, away_goals_conceded_last_5, away_rest_days,
    weather_status, weather_lead_days, forecast_fetched_at, temperature_c, precipitation_mm,
    precipitation_probability, wind_speed_kmh, weather_code,
    market_prob_home, market_prob_draw, market_prob_away, bookmaker_count, odds_seen_at,
    built_at
)
WITH unpacked AS (
    SELECT
        CAST(JSON_VALUE(m, '$.id') AS INT64)                   AS match_id,
        CAST(JSON_VALUE(m, '$.season.id') AS INT64)            AS season_id,
        JSON_VALUE(m, '$.competition.code')                    AS competition_code,
        TIMESTAMP(JSON_VALUE(m, '$.utcDate'))                  AS utc_kickoff,
        JSON_VALUE(m, '$.status')                              AS status,
        JSON_VALUE(m, '$.stage')                               AS stage,
        CAST(JSON_VALUE(m, '$.matchday') AS INT64)             AS matchday,
        CAST(JSON_VALUE(m, '$.homeTeam.id') AS INT64)          AS home_team_id,
        CAST(JSON_VALUE(m, '$.awayTeam.id') AS INT64)          AS away_team_id,
        CAST(JSON_VALUE(m, '$.score.fullTime.home') AS INT64)  AS home_goals,
        CAST(JSON_VALUE(m, '$.score.fullTime.away') AS INT64)  AS away_goals,
        TIMESTAMP(JSON_VALUE(m, '$.lastUpdated'))              AS last_updated,
        r.ingestion_date,
        r.ingested_at
    FROM {{ raw }}.football_data AS r,
         UNNEST(JSON_QUERY_ARRAY(r.payload, '$.matches')) AS m
    WHERE r.endpoint LIKE '%/matches'
      AND r.ingestion_date <= {{ logical_date }}
      AND JSON_VALUE(m, '$.homeTeam.id') IS NOT NULL
      AND JSON_VALUE(m, '$.awayTeam.id') IS NOT NULL
),
known AS (
    -- Every match as the lake knew it at the end of the logical date.
    SELECT *
    FROM unpacked
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY match_id
        ORDER BY ingestion_date DESC, last_updated DESC, ingested_at DESC
    ) = 1
),
upcoming AS (
    SELECT *
    FROM known
    WHERE status != 'FINISHED'
      AND utc_kickoff > {{ snapshot_at }}
      -- the same rule as fact_match: both clubs must be in the dimension
      AND home_team_id IN (SELECT team_id FROM {{ curated }}.dim_team)
      AND away_team_id IN (SELECT team_id FROM {{ curated }}.dim_team)
),
appearances AS (
    SELECT match_id, utc_kickoff, status = 'FINISHED' AS is_finished,
           home_team_id AS team_id, home_goals AS goals_for, away_goals AS goals_against
    FROM known
    UNION ALL
    SELECT match_id, utc_kickoff, status = 'FINISHED',
           away_team_id, away_goals, home_goals
    FROM known
),
sides AS (
    -- the two clubs of every upcoming match
    SELECT match_id, utc_kickoff, home_team_id AS team_id, TRUE AS is_home FROM upcoming
    UNION ALL
    SELECT match_id, utc_kickoff, away_team_id, FALSE FROM upcoming
),
last_five AS (
    -- The five most recent matches the club had finished, as known that day,
    -- before this kick-off (the rule of fact_team_match_form).
    SELECT s.match_id, s.team_id, p.goals_for, p.goals_against, p.utc_kickoff AS prior_kickoff
    FROM sides AS s
    JOIN appearances AS p
      ON p.team_id = s.team_id
     AND p.is_finished
     AND p.utc_kickoff < s.utc_kickoff
     AND p.goals_for IS NOT NULL
     AND p.goals_against IS NOT NULL
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY s.match_id, s.team_id ORDER BY p.utc_kickoff DESC
    ) <= 5
),
form AS (
    SELECT s.match_id, s.is_home,
           COUNT(l.prior_kickoff)                  AS matches_considered,
           COUNTIF(l.goals_for > l.goals_against)  AS wins,
           COUNTIF(l.goals_for = l.goals_against)  AS draws,
           COUNTIF(l.goals_for < l.goals_against)  AS losses,
           IFNULL(SUM(l.goals_for), 0)             AS goals_for,
           IFNULL(SUM(l.goals_against), 0)         AS goals_against,
           MAX(l.prior_kickoff)                    AS last_kickoff
    FROM sides AS s
    LEFT JOIN last_five AS l
           ON l.match_id = s.match_id AND l.team_id = s.team_id
    GROUP BY s.match_id, s.is_home
),
forecast AS (
    -- The newest forecast for the kick-off hour stored by that day and
    -- fetched before the kick-off.
    SELECT u.match_id, f.ingestion_date, f.fetched_at, f.temperature_c, f.precipitation_mm,
           f.precipitation_probability, f.wind_speed_kmh, f.weather_code
    FROM upcoming AS u
    JOIN {{ staging }}.weather_forecast AS f
      ON f.venue_team_id = u.home_team_id
     AND f.forecast_hour_utc = TIMESTAMP_TRUNC(u.utc_kickoff, HOUR, 'UTC')
     AND f.fetched_at < u.utc_kickoff
    WHERE f.temperature_c IS NOT NULL
      AND f.ingestion_date <= {{ logical_date }}
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY u.match_id ORDER BY f.ingestion_date DESC, f.fetched_at DESC
    ) = 1
),
venues AS (
    -- Whether the home stadium had been resolved by that day.
    SELECT team_id, review_status
    FROM {{ raw }}.osm_venues
    WHERE ingestion_date <= {{ logical_date }}
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY team_id ORDER BY ingestion_date DESC, ingested_at DESC
    ) = 1
),
quotes AS (
    -- Every bookmaker quote fetched by the end of the day and before kick-off.
    -- Replayed sample prices are fictional: they count only in a sample replay.
    SELECT x.match_id, s.bookmaker_key, s.fetched_at, s.source_updated_at,
           MAX(IF(s.outcome_role = 'HOME', s.price, NULL)) AS home_price,
           MAX(IF(s.outcome_role = 'DRAW', s.price, NULL)) AS draw_price,
           MAX(IF(s.outcome_role = 'AWAY', s.price, NULL)) AS away_price
    FROM {{ staging }}.bookmaker_odds AS s
    JOIN {{ staging }}.odds_event_match AS x
      ON x.event_id = s.event_id AND x.match_id IS NOT NULL
    JOIN upcoming AS u ON u.match_id = x.match_id
    WHERE s.market_key = 'h2h'
      AND s.fetched_at < u.utc_kickoff
      AND DATE(s.fetched_at, 'Europe/Zurich') <= {{ logical_date }}
      AND (s.source NOT LIKE '%(sample)' OR {{ sample_replay }})
    GROUP BY x.match_id, s.bookmaker_key, s.fetched_at, s.source_updated_at
),
newest_quotes AS (
    -- Each bookmaker's newest complete quote: the market's view at that moment.
    SELECT *
    FROM quotes
    WHERE home_price IS NOT NULL AND draw_price IS NOT NULL AND away_price IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY match_id, bookmaker_key ORDER BY fetched_at DESC, source_updated_at DESC
    ) = 1
),
market AS (
    -- Margin removed per bookmaker, then averaged across bookmakers.
    SELECT match_id,
           AVG((1 / home_price) / (1 / home_price + 1 / draw_price + 1 / away_price)) AS prob_home,
           AVG((1 / draw_price) / (1 / home_price + 1 / draw_price + 1 / away_price)) AS prob_draw,
           AVG((1 / away_price) / (1 / home_price + 1 / draw_price + 1 / away_price)) AS prob_away,
           COUNT(*)                                                                   AS bookmakers,
           MAX(fetched_at)                                                            AS seen_at
    FROM newest_quotes
    GROUP BY match_id
)
SELECT
    {{ logical_date }},
    {{ snapshot_at }},
    u.match_id,
    u.competition_code,
    u.season_id,
    DATE(u.utc_kickoff, 'UTC'),
    u.utc_kickoff,
    DATE_DIFF(DATE(u.utc_kickoff, 'UTC'), {{ logical_date }}, DAY),
    -- whole hours, from seconds (see 230 for why)
    DIV(TIMESTAMP_DIFF(u.utc_kickoff, {{ snapshot_at }}, SECOND), 3600),
    u.stage,
    u.matchday,
    u.status,
    u.home_team_id,
    u.away_team_id,
    fh.matches_considered, fh.wins, fh.draws, fh.losses, fh.wins * 3 + fh.draws,
    fh.goals_for, fh.goals_against,
    DIV(TIMESTAMP_DIFF(u.utc_kickoff, fh.last_kickoff, SECOND), 86400),
    fa.matches_considered, fa.wins, fa.draws, fa.losses, fa.wins * 3 + fa.draws,
    fa.goals_for, fa.goals_against,
    DIV(TIMESTAMP_DIFF(u.utc_kickoff, fa.last_kickoff, SECOND), 86400),
    CASE
        WHEN w.match_id IS NOT NULL THEN 'AVAILABLE'
        WHEN v.review_status IS NULL OR v.review_status != 'RESOLVED' THEN 'VENUE_UNKNOWN'
        WHEN DATE(u.utc_kickoff, 'UTC') > DATE_ADD({{ logical_date }}, INTERVAL 15 DAY)
            THEN 'NOT_YET_AVAILABLE'
        ELSE 'MISSING'
    END,
    DATE_DIFF(DATE(u.utc_kickoff, 'UTC'), w.ingestion_date, DAY),
    w.fetched_at,
    w.temperature_c,
    w.precipitation_mm,
    w.precipitation_probability,
    w.wind_speed_kmh,
    w.weather_code,
    CAST(ROUND(CAST(mk.prob_home AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(mk.prob_draw AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(mk.prob_away AS BIGNUMERIC), 5) AS NUMERIC),
    IFNULL(mk.bookmakers, 0),
    mk.seen_at,
    CURRENT_TIMESTAMP()
FROM upcoming AS u
JOIN form AS fh ON fh.match_id = u.match_id AND fh.is_home = TRUE
JOIN form AS fa ON fa.match_id = u.match_id AND fa.is_home = FALSE
LEFT JOIN forecast AS w ON w.match_id = u.match_id
LEFT JOIN venues AS v ON v.team_id = u.home_team_id
LEFT JOIN market AS mk ON mk.match_id = u.match_id;
