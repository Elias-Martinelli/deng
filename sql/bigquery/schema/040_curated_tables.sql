-- Curated: the data product. Every table states its grain in its description,
-- because "what does one row represent?" is the first question about any table
-- (docs/data-model.md has the full model, local and cloud).
--
-- A star schema around the match:
--   dimensions  dim_team, dim_venue, dim_date
--   facts       fact_match (the label), fact_team_match_form, fact_match_weather,
--               fact_bookmaker_odds, fact_match_prediction
--   training    fact_match_snapshot - one row per upcoming match per run date,
--               holding only what was known that day
--
-- Partitioning follows the two ways the product is read:
--   * by time of the match ("matches of a season", "odds of October's matches"):
--     the match facts are partitioned by MONTH of match_date - a season spans
--     about ten partitions, and a day-partition would hold a handful of rows;
--   * by the day knowledge was recorded ("what did we know on day D"): the
--     history facts are partitioned by that DAY (as_of_date, snapshot_date),
--     and each run replaces exactly its own partition.
-- Clustering puts the columns the queries filter and join on next.

CREATE TABLE IF NOT EXISTS {{ curated }}.dim_team (
    team_id                INT64   NOT NULL,
    name                   STRING  NOT NULL,
    short_name             STRING,
    tla                    STRING,
    country                STRING,
    venue                  STRING,
    crest_url              STRING,
    competitions           ARRAY<STRING>,
    has_domestic_coverage  BOOL    NOT NULL,
    updated_at             TIMESTAMP NOT NULL
)
CLUSTER BY team_id
OPTIONS (description = 'Grain: one row per team. Dimension - descriptive attributes, no measures.');

CREATE TABLE IF NOT EXISTS {{ curated }}.dim_venue (
    team_id             INT64   NOT NULL,
    venue_name          STRING,
    api_venue_name      STRING,
    latitude            NUMERIC,
    longitude           NUMERIC,
    timezone            STRING,
    coordinates_status  STRING  NOT NULL,
    osm_reference       STRING,
    updated_at          TIMESTAMP NOT NULL
)
CLUSTER BY team_id
OPTIONS (description = 'Grain: one row per club home venue (keyed by team). Coordinates for the weather, or the reason there are none.');

CREATE TABLE IF NOT EXISTS {{ curated }}.dim_date (
    date_day      DATE    NOT NULL,
    year          INT64   NOT NULL,
    quarter       INT64   NOT NULL,
    month         INT64   NOT NULL,
    month_name    STRING  NOT NULL,
    day_of_month  INT64   NOT NULL,
    iso_year      INT64   NOT NULL,
    iso_week      INT64   NOT NULL,
    day_of_week   INT64   NOT NULL,
    day_name      STRING  NOT NULL,
    is_weekend    BOOL    NOT NULL,
    season_label  STRING  NOT NULL,
    match_count   INT64   NOT NULL
)
OPTIONS (description = 'Grain: one row per calendar day of every year that has a match. Dimension for match_date, snapshot_date and as_of_date: weekday, ISO week, European season (July-June), matches that day.');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_match (
    match_id          INT64     NOT NULL,
    competition_code  STRING,
    season_id         INT64     NOT NULL,
    utc_kickoff       TIMESTAMP NOT NULL,
    match_date        DATE      NOT NULL,
    stage             STRING    NOT NULL,
    matchday          INT64,
    status            STRING    NOT NULL,
    is_finished       BOOL      NOT NULL,
    is_upcoming       BOOL      NOT NULL,
    home_team_id      INT64     NOT NULL,
    away_team_id      INT64     NOT NULL,
    home_goals        INT64,
    away_goals        INT64,
    goal_difference   INT64,
    outcome           STRING,
    home_goals_90min  INT64,
    away_goals_90min  INT64,
    outcome_90min     STRING,
    updated_at        TIMESTAMP NOT NULL
)
PARTITION BY DATE_TRUNC(match_date, MONTH)
CLUSTER BY competition_code, home_team_id, away_team_id
OPTIONS (description = 'Grain: one row per match. Fact table; measures are the goals and the derived outcome - the label: HOME_WIN / DRAW / AWAY_WIN, NULL until played. outcome_90min ignores extra time.');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_team_match_form (
    match_id                INT64     NOT NULL,
    team_id                 INT64     NOT NULL,
    match_date              DATE      NOT NULL,
    is_home                 BOOL      NOT NULL,
    opponent_team_id        INT64     NOT NULL,
    matches_considered      INT64     NOT NULL,
    wins_last_5             INT64     NOT NULL,
    draws_last_5            INT64     NOT NULL,
    losses_last_5           INT64     NOT NULL,
    goals_scored_last_5     INT64     NOT NULL,
    goals_conceded_last_5   INT64     NOT NULL,
    goal_difference_last_5  INT64     NOT NULL,
    points_last_5           INT64     NOT NULL,
    days_since_last_match   INT64,
    computed_at             TIMESTAMP NOT NULL
)
PARTITION BY DATE_TRUNC(match_date, MONTH)
CLUSTER BY team_id, match_id
OPTIONS (description = 'Grain: one row per team per match - that team\'s form going into it, from matches finished strictly before the kick-off.');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_match_weather (
    match_id                   INT64     NOT NULL,
    match_date                 DATE      NOT NULL,
    venue_team_id              INT64     NOT NULL,
    weather_status             STRING    NOT NULL,
    kickoff_hour_utc           TIMESTAMP NOT NULL,
    forecast_ingestion_date    DATE,
    forecast_fetched_at        TIMESTAMP,
    lead_days                  INT64,
    temperature_c              NUMERIC,
    precipitation_mm           NUMERIC,
    precipitation_probability  INT64,
    wind_speed_kmh             NUMERIC,
    weather_code               INT64,
    as_of_date                 DATE      NOT NULL,
    updated_at                 TIMESTAMP NOT NULL
)
PARTITION BY DATE_TRUNC(match_date, MONTH)
CLUSTER BY weather_status, match_id
OPTIONS (description = 'Grain: one row per match. The newest forecast fetched before kick-off for the kick-off hour, or the reason there is none (weather_status).');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_match_prediction (
    match_id                   INT64     NOT NULL,
    model_version              STRING    NOT NULL,
    as_of_date                 DATE      NOT NULL,
    predicted_at               TIMESTAMP NOT NULL,
    is_pre_match               BOOL      NOT NULL,
    home_prob                  NUMERIC   NOT NULL,
    draw_prob                  NUMERIC   NOT NULL,
    away_prob                  NUMERIC   NOT NULL,
    expected_home_goals        NUMERIC,
    expected_away_goals        NUMERIC,
    home_matches_considered    INT64     NOT NULL,
    away_matches_considered    INT64     NOT NULL,
    league_matches_considered  INT64     NOT NULL
)
PARTITION BY as_of_date
CLUSTER BY match_id
OPTIONS (description = 'Grain: one row per match, model version and run date - the baseline model\'s HOME/DRAW/AWAY probabilities as of that run. Each run replaces only its own partition.');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_bookmaker_odds (
    odds_id            INT64     NOT NULL,
    match_id           INT64     NOT NULL,
    match_date         DATE      NOT NULL,
    bookmaker_key      STRING    NOT NULL,
    bookmaker_title    STRING    NOT NULL,
    market_key         STRING    NOT NULL,
    source_updated_at  TIMESTAMP NOT NULL,
    first_seen_at      TIMESTAMP NOT NULL,
    last_seen_at       TIMESTAMP NOT NULL,
    home_price         NUMERIC,
    draw_price         NUMERIC,
    away_price         NUMERIC,
    is_complete        BOOL      NOT NULL,
    overround          NUMERIC,
    home_prob_fair     NUMERIC,
    draw_prob_fair     NUMERIC,
    away_prob_fair     NUMERIC,
    updated_at         TIMESTAMP NOT NULL
)
PARTITION BY DATE_TRUNC(match_date, MONTH)
CLUSTER BY match_id, bookmaker_key
OPTIONS (description = 'Grain: one row per match, bookmaker, market and distinct quote (source timestamp + prices) - one row per odds change, with the fetch interval that observed it.');

CREATE TABLE IF NOT EXISTS {{ curated }}.fact_match_snapshot (
    snapshot_date               DATE      NOT NULL,
    snapshot_at                 TIMESTAMP NOT NULL,
    match_id                    INT64     NOT NULL,
    competition_code            STRING,
    season_id                   INT64,
    match_date                  DATE      NOT NULL,
    utc_kickoff                 TIMESTAMP NOT NULL,
    days_to_kickoff             INT64     NOT NULL,
    hours_to_kickoff            INT64     NOT NULL,
    stage                       STRING,
    matchday                    INT64,
    status_as_known             STRING    NOT NULL,
    home_team_id                INT64     NOT NULL,
    away_team_id                INT64     NOT NULL,
    home_form_matches           INT64     NOT NULL,
    home_form_wins              INT64     NOT NULL,
    home_form_draws             INT64     NOT NULL,
    home_form_losses            INT64     NOT NULL,
    home_form_points            INT64     NOT NULL,
    home_goals_scored_last_5    INT64     NOT NULL,
    home_goals_conceded_last_5  INT64     NOT NULL,
    home_rest_days              INT64,
    away_form_matches           INT64     NOT NULL,
    away_form_wins              INT64     NOT NULL,
    away_form_draws             INT64     NOT NULL,
    away_form_losses            INT64     NOT NULL,
    away_form_points            INT64     NOT NULL,
    away_goals_scored_last_5    INT64     NOT NULL,
    away_goals_conceded_last_5  INT64     NOT NULL,
    away_rest_days              INT64,
    weather_status              STRING    NOT NULL,
    weather_lead_days           INT64,
    forecast_fetched_at         TIMESTAMP,
    temperature_c               NUMERIC,
    precipitation_mm            NUMERIC,
    precipitation_probability   INT64,
    wind_speed_kmh              NUMERIC,
    weather_code                INT64,
    market_prob_home            NUMERIC,
    market_prob_draw            NUMERIC,
    market_prob_away            NUMERIC,
    bookmaker_count             INT64     NOT NULL,
    odds_seen_at                TIMESTAMP,
    built_at                    TIMESTAMP NOT NULL
)
PARTITION BY snapshot_date
CLUSTER BY days_to_kickoff, match_id
OPTIONS (description = 'Grain: one row per upcoming match per pipeline run date (snapshot_date) - only what the lake held at the end of that day. The training table: WHERE days_to_kickoff = N gives the features N days before kick-off.');
