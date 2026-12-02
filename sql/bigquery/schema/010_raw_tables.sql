-- Raw zone in BigQuery: the answers of the data lake, one table per source.
--
-- The bucket is the system of record (deng.cloud.lake). These tables are the
-- copy of it that SQL can read, loaded one ingestion date at a time by
-- deng.cloud.warehouse: the day's objects are loaded into <table>__landing,
-- then that day's partition is replaced in one transaction. Reloading a day
-- therefore never duplicates it, and the whole zone can be rebuilt from the
-- bucket at any time (`python -m deng.cloud load --all`).
--
-- Columns are the envelope the ingestion writes (deng.cloud.lake.ENVELOPE_FIELDS;
-- tests/test_cloud_lake.py keeps both in step). The payload stays JSON,
-- exactly as the API sent it - interpretation starts in staging.
--
-- Partitioned by ingestion_date: a load replaces exactly one partition, and
-- "what was stored on day D", the access pattern of the history tables, reads
-- one. Clustered by the column the transformations filter on next.

CREATE TABLE IF NOT EXISTS {{ raw }}.football_data (
    source          STRING    NOT NULL,
    endpoint        STRING    NOT NULL,
    request_params  JSON,
    request_url     STRING,
    ingestion_date  DATE      NOT NULL,
    ingested_at     TIMESTAMP NOT NULL,
    run_id          STRING,
    payload_hash    STRING    NOT NULL,
    record_count    INT64,
    payload         JSON      NOT NULL
)
PARTITION BY ingestion_date
CLUSTER BY endpoint
OPTIONS (description = 'Grain: one row per (source, endpoint, request parameters, ingestion date) - one football-data.org answer on one day, from raw/football_data/ in the lake.');

CREATE TABLE IF NOT EXISTS {{ raw }}.osm_venues (
    source          STRING    NOT NULL,
    endpoint        STRING    NOT NULL,
    team_id         INT64     NOT NULL,
    request_params  JSON,
    request_url     STRING,
    ingestion_date  DATE      NOT NULL,
    ingested_at     TIMESTAMP NOT NULL,
    run_id          STRING,
    payload_hash    STRING    NOT NULL,
    review_status   STRING    NOT NULL,
    review_note     STRING,
    timezone        STRING,
    payload         JSON
)
PARTITION BY ingestion_date
CLUSTER BY team_id
OPTIONS (description = 'Grain: one OpenStreetMap answer per club per ingestion date (asked once per club), with our review verdict next to the untouched payload.');

CREATE TABLE IF NOT EXISTS {{ raw }}.team_crests (
    crest_url       STRING    NOT NULL,
    team_id         INT64     NOT NULL,
    content_type    STRING    NOT NULL,
    image_sha256    STRING    NOT NULL,
    byte_size       INT64     NOT NULL,
    image_object    STRING    NOT NULL,
    ingestion_date  DATE      NOT NULL,
    fetched_at      TIMESTAMP NOT NULL,
    run_id          STRING
)
PARTITION BY ingestion_date
CLUSTER BY team_id
OPTIONS (description = 'Grain: one row per stored crest URL. The image itself stays in the lake (image_object); fetched once per URL.');

CREATE TABLE IF NOT EXISTS {{ raw }}.open_meteo (
    source          STRING    NOT NULL,
    endpoint        STRING    NOT NULL,
    venue_team_id   INT64     NOT NULL,
    request_params  JSON,
    request_url     STRING,
    ingestion_date  DATE      NOT NULL,
    ingested_at     TIMESTAMP NOT NULL,
    run_id          STRING,
    payload_hash    STRING    NOT NULL,
    payload         JSON      NOT NULL
)
PARTITION BY ingestion_date
CLUSTER BY venue_team_id
OPTIONS (description = 'Grain: one forecast answer for one venue on one ingestion date. ingested_at is the receipt time the weather leakage guard compares with the kick-off.');

CREATE TABLE IF NOT EXISTS {{ raw }}.odds_api (
    source              STRING    NOT NULL,
    endpoint            STRING    NOT NULL,
    request_key         STRING    NOT NULL,
    fetch_key           STRING    NOT NULL,
    request_params      JSON,
    request_url         STRING,
    ingestion_date      DATE      NOT NULL,
    ingested_at         TIMESTAMP NOT NULL,
    run_id              STRING,
    payload_hash        STRING    NOT NULL,
    event_count         INT64,
    requests_remaining  INT64,
    requests_used       INT64,
    requests_last       INT64,
    payload             JSON      NOT NULL
)
PARTITION BY ingestion_date
CLUSTER BY request_key
OPTIONS (description = 'Grain: one row per fetch from The Odds API (append-only: the intraday history is the data). ingested_at is the fetch time.');
