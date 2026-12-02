-- Views for consumers of the data product. They add no logic of their own -
-- they select and join what the curated tables hold. Local twins:
-- sql/schema/006, 008, 011 and 017. Created by `cloud init`; CREATE OR REPLACE
-- makes re-running it safe.

-- The newest forecast per match and model version.
CREATE OR REPLACE VIEW {{ curated }}.match_prediction_latest
OPTIONS (description = 'Grain: one row per match and model version - the newest forecast.')
AS
SELECT *
FROM {{ curated }}.fact_match_prediction
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY match_id, model_version ORDER BY as_of_date DESC, predicted_at DESC
) = 1;

-- The newest quote per match, bookmaker and market, and whether the newest
-- fetch *of the same request* still carried it (a fetch for another league
-- must not mark this one's prices as withdrawn - the fix of 017).
CREATE OR REPLACE VIEW {{ curated }}.bookmaker_odds_latest
OPTIONS (description = 'Grain: one row per match, bookmaker and market - the newest quote, flagged when the latest fetch of its request no longer carried it.')
AS
WITH match_scopes AS (
    SELECT DISTINCT x.match_id, s.source, s.request_key
    FROM {{ staging }}.bookmaker_odds AS s
    JOIN {{ staging }}.odds_event_match AS x ON x.event_id = s.event_id
    WHERE x.match_id IS NOT NULL
),
latest_fetch AS (
    SELECT scope.match_id, MAX(r.ingested_at) AS latest_fetch_at
    FROM match_scopes AS scope
    JOIN {{ raw }}.odds_api AS r
      ON r.source = scope.source AND r.request_key = scope.request_key
    GROUP BY scope.match_id
)
SELECT o.odds_id, o.match_id, o.bookmaker_key, o.bookmaker_title, o.market_key,
       o.source_updated_at, o.first_seen_at, o.last_seen_at,
       o.home_price, o.draw_price, o.away_price, o.is_complete, o.overround,
       o.home_prob_fair, o.draw_prob_fair, o.away_prob_fair,
       f.latest_fetch_at,
       o.last_seen_at >= f.latest_fetch_at AS is_current
FROM {{ curated }}.fact_bookmaker_odds AS o
JOIN latest_fetch AS f ON f.match_id = o.match_id
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY o.match_id, o.bookmaker_key, o.market_key
    ORDER BY o.last_seen_at DESC, o.source_updated_at DESC
) = 1;

-- Model against market, side by side, the two timestamps kept apart. The
-- deviation is a *model deviation* in percentage points, not a betting edge.
CREATE OR REPLACE VIEW {{ curated }}.odds_comparison_latest
OPTIONS (description = 'Grain: one row per match, model version, bookmaker and market - newest forecast against newest quote.')
AS
SELECT p.match_id, p.model_version, p.predicted_at, p.as_of_date, p.is_pre_match,
       o.bookmaker_key, o.bookmaker_title, o.market_key,
       o.source_updated_at, o.last_seen_at AS odds_fetched_at, o.latest_fetch_at,
       o.is_current, o.is_complete, o.overround,
       p.home_prob, p.draw_prob, p.away_prob,
       ROUND(1 / p.home_prob, 2) AS home_model_odds,
       ROUND(1 / p.draw_prob, 2) AS draw_model_odds,
       ROUND(1 / p.away_prob, 2) AS away_model_odds,
       o.home_price, o.draw_price, o.away_price,
       o.home_prob_fair, o.draw_prob_fair, o.away_prob_fair,
       ROUND((p.home_prob - o.home_prob_fair) * 100, 1) AS home_deviation_pp,
       ROUND((p.draw_prob - o.draw_prob_fair) * 100, 1) AS draw_deviation_pp,
       ROUND((p.away_prob - o.away_prob_fair) * 100, 1) AS away_deviation_pp
FROM {{ curated }}.match_prediction_latest AS p
JOIN {{ curated }}.bookmaker_odds_latest AS o ON o.match_id = p.match_id;

-- What a model would read about a match *today*: the label plus every feature
-- known before kick-off, one row per match (cf. sql/schema/011_model_features.sql).
CREATE OR REPLACE VIEW {{ curated }}.model_features
OPTIONS (description = 'Grain: one row per match. Label (outcome) plus the features known before kick-off, as of the latest run.')
AS
WITH market AS (
    SELECT match_id,
           AVG(home_prob_fair)            AS fair_prob_home,
           AVG(draw_prob_fair)            AS fair_prob_draw,
           AVG(away_prob_fair)            AS fair_prob_away,
           COUNT(DISTINCT bookmaker_key)  AS bookmaker_count
    FROM {{ curated }}.bookmaker_odds_latest
    GROUP BY match_id
)
SELECT
    m.match_id,
    m.competition_code,
    m.season_id,
    m.match_date,
    m.utc_kickoff,
    m.matchday,
    m.is_finished,
    h.name                          AS home_team,
    a.name                          AS away_team,
    m.outcome,
    m.outcome_90min,
    m.home_goals,
    m.away_goals,
    fh.matches_considered           AS home_form_matches,
    fh.points_last_5                AS home_form_points,
    fh.goals_scored_last_5          AS home_goals_scored_last_5,
    fh.goals_conceded_last_5        AS home_goals_conceded_last_5,
    fh.days_since_last_match        AS home_rest_days,
    fa.matches_considered           AS away_form_matches,
    fa.points_last_5                AS away_form_points,
    fa.goals_scored_last_5          AS away_goals_scored_last_5,
    fa.goals_conceded_last_5        AS away_goals_conceded_last_5,
    fa.days_since_last_match        AS away_rest_days,
    w.weather_status,
    w.temperature_c,
    w.precipitation_probability,
    w.wind_speed_kmh,
    w.lead_days                     AS weather_lead_days,
    p.home_prob                     AS model_prob_home,
    p.draw_prob                     AS model_prob_draw,
    p.away_prob                     AS model_prob_away,
    o.fair_prob_home,
    o.fair_prob_draw,
    o.fair_prob_away,
    IFNULL(o.bookmaker_count, 0)    AS bookmaker_count
FROM {{ curated }}.fact_match AS m
JOIN {{ curated }}.dim_team AS h ON h.team_id = m.home_team_id
JOIN {{ curated }}.dim_team AS a ON a.team_id = m.away_team_id
LEFT JOIN {{ curated }}.fact_team_match_form AS fh
       ON fh.match_id = m.match_id AND fh.team_id = m.home_team_id
LEFT JOIN {{ curated }}.fact_team_match_form AS fa
       ON fa.match_id = m.match_id AND fa.team_id = m.away_team_id
LEFT JOIN {{ curated }}.fact_match_weather AS w ON w.match_id = m.match_id
LEFT JOIN {{ curated }}.match_prediction_latest AS p ON p.match_id = m.match_id
LEFT JOIN market AS o ON o.match_id = m.match_id;

-- The training set: every snapshot row with the result the match had in the
-- end. The features are what was known on snapshot_date; the label is today's
-- knowledge - that is what a label is. Unplayed matches have label_available = false.
CREATE OR REPLACE VIEW {{ curated }}.training_snapshot
OPTIONS (description = 'Grain: one row per upcoming match per snapshot date (fact_match_snapshot) plus its eventual label. Filter label_available and days_to_kickoff to get a training set.')
AS
SELECT
    s.*,
    m.outcome_90min IS NOT NULL    AS label_available,
    m.outcome_90min                AS label_outcome_90min,
    m.outcome                      AS label_outcome,
    m.home_goals_90min             AS label_home_goals_90min,
    m.away_goals_90min             AS label_away_goals_90min
FROM {{ curated }}.fact_match_snapshot AS s
LEFT JOIN {{ curated }}.fact_match AS m ON m.match_id = s.match_id;

-- The crest behind each team's current crest URL. The image stays in the lake;
-- this points at it (cf. sql/schema/006_team_crests.sql).
CREATE OR REPLACE VIEW {{ curated }}.team_crest
OPTIONS (description = 'Grain: one row per team with a stored crest. image_object is the object in the lake bucket.')
AS
SELECT d.team_id, c.content_type, c.image_object, c.image_sha256
FROM {{ curated }}.dim_team AS d
JOIN {{ raw }}.team_crests AS c ON c.crest_url = d.crest_url
WHERE TRUE
QUALIFY ROW_NUMBER() OVER (PARTITION BY d.team_id ORDER BY c.fetched_at DESC) = 1;
