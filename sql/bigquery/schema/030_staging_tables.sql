-- Staging: the raw JSON unpacked into typed columns - shape only, no business
-- logic, as in PostgreSQL (sql/schema/004_staging_tables.sql).
--
-- Every staging table is rebuilt from the raw zone on every run (DELETE +
-- INSERT in one transaction, sql/bigquery/transform/1xx-4xx). "Newest answer
-- wins" therefore holds by construction, and a rerun of any date returns the
-- same table.
--
-- Small current-state tables are clustered, not partitioned: they stay far
-- below the size where a partition saves anything. The two history tables
-- (standings, weather_forecast) are partitioned by the day they were observed,
-- because that is how they are read: "the forecast as fetched up to day D".

CREATE TABLE IF NOT EXISTS {{ staging }}.matches (
    match_id          INT64     NOT NULL,
    season_id         INT64     NOT NULL,
    competition_code  STRING,
    utc_kickoff       TIMESTAMP NOT NULL,
    match_date        DATE      NOT NULL,
    status            STRING    NOT NULL,
    stage             STRING    NOT NULL,
    matchday          INT64,
    home_team_id      INT64     NOT NULL,
    away_team_id      INT64     NOT NULL,
    home_goals        INT64,
    away_goals        INT64,
    home_goals_ht     INT64,
    away_goals_ht     INT64,
    home_goals_90min  INT64,
    away_goals_90min  INT64,
    winner            STRING,
    duration          STRING,
    last_updated      TIMESTAMP,
    ingestion_date    DATE      NOT NULL,
    loaded_at         TIMESTAMP NOT NULL
)
CLUSTER BY competition_code, match_id
OPTIONS (description = 'Grain: one row per match (match_id) - the newest version any stored football answer holds. ingestion_date is the day of that answer.');

CREATE TABLE IF NOT EXISTS {{ staging }}.teams (
    team_id         INT64     NOT NULL,
    name            STRING    NOT NULL,
    short_name      STRING,
    tla             STRING,
    crest_url       STRING,
    founded         INT64,
    club_colors     STRING,
    venue           STRING,
    website         STRING,
    area_name       STRING,
    competitions    ARRAY<STRING>,
    ingestion_date  DATE      NOT NULL,
    loaded_at       TIMESTAMP NOT NULL
)
CLUSTER BY team_id
OPTIONS (description = 'Grain: one row per club (team_id), from the newest teams answer; a current-season answer wins over a past season\'s.');

CREATE TABLE IF NOT EXISTS {{ staging }}.standings (
    season_id        INT64     NOT NULL,
    team_id          INT64     NOT NULL,
    position         INT64     NOT NULL,
    played_games     INT64     NOT NULL,
    won              INT64     NOT NULL,
    draw             INT64     NOT NULL,
    lost             INT64     NOT NULL,
    points           INT64     NOT NULL,
    goals_for        INT64     NOT NULL,
    goals_against    INT64     NOT NULL,
    goal_difference  INT64     NOT NULL,
    ingestion_date   DATE      NOT NULL,
    loaded_at        TIMESTAMP NOT NULL
)
PARTITION BY ingestion_date
CLUSTER BY season_id, team_id
OPTIONS (description = 'Grain: one row per team per season per ingestion date - a point-in-time snapshot of the league table.');

CREATE TABLE IF NOT EXISTS {{ staging }}.venues (
    team_id     INT64   NOT NULL,
    team_name   STRING  NOT NULL,
    api_venue   STRING,
    osm_name    STRING,
    latitude    NUMERIC,
    longitude   NUMERIC,
    timezone    STRING,
    osm_type    STRING,
    osm_id      INT64,
    status      STRING  NOT NULL,
    note        STRING
)
CLUSTER BY team_id
OPTIONS (description = 'Grain: one row per club (its home venue), from the newest OpenStreetMap answer.');

CREATE TABLE IF NOT EXISTS {{ staging }}.weather_forecast (
    venue_team_id              INT64     NOT NULL,
    forecast_hour_utc          TIMESTAMP NOT NULL,
    ingestion_date             DATE      NOT NULL,
    fetched_at                 TIMESTAMP NOT NULL,
    temperature_c              NUMERIC,
    precipitation_mm           NUMERIC,
    precipitation_probability  INT64,
    wind_speed_kmh             NUMERIC,
    weather_code               INT64,
    loaded_at                  TIMESTAMP NOT NULL
)
PARTITION BY ingestion_date
CLUSTER BY venue_team_id, forecast_hour_utc
OPTIONS (description = 'Grain: one row per venue per forecast hour per ingestion date - every day\'s forecast is kept.');

CREATE TABLE IF NOT EXISTS {{ staging }}.bookmaker_odds (
    fetch_key          STRING    NOT NULL,
    request_key        STRING    NOT NULL,
    source             STRING    NOT NULL,
    fetched_at         TIMESTAMP NOT NULL,
    event_id           STRING    NOT NULL,
    commence_time      TIMESTAMP NOT NULL,
    home_team_name     STRING    NOT NULL,
    away_team_name     STRING    NOT NULL,
    bookmaker_key      STRING    NOT NULL,
    bookmaker_title    STRING    NOT NULL,
    market_key         STRING    NOT NULL,
    source_updated_at  TIMESTAMP NOT NULL,
    outcome_role       STRING    NOT NULL,
    outcome_name       STRING    NOT NULL,
    price              NUMERIC   NOT NULL,
    loaded_at          TIMESTAMP NOT NULL
)
PARTITION BY DATE(fetched_at)
CLUSTER BY event_id, bookmaker_key
OPTIONS (description = 'Grain: one row per fetch, event, bookmaker, market and outcome - a quoted decimal price, names as the bookmakers spell them.');

CREATE TABLE IF NOT EXISTS {{ staging }}.odds_event_match (
    event_id        STRING    NOT NULL,
    match_id        INT64,
    commence_time   TIMESTAMP NOT NULL,
    home_team_name  STRING    NOT NULL,
    away_team_name  STRING    NOT NULL,
    method          STRING    NOT NULL,
    confidence      NUMERIC,
    note            STRING,
    matched_at      TIMESTAMP NOT NULL
)
CLUSTER BY event_id
OPTIONS (description = 'Grain: one row per bookmaker event - the fixture it was resolved to by kick-off time and team names, or UNMATCHED (match_id NULL).');
