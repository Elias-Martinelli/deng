# Analytical Data Model

The module requires that we state, for every final table, **what one row
represents**. Each grain below is also a `COMMENT ON TABLE` in the database, so
`\d+` and the notebook show the same answer as this document — documentation
that cannot drift away from the schema.

## Layers

```
raw          API payloads exactly as received (JSONB)     append/upsert per day
  ↓  shape only: flatten, cast, rename
staging      typed tables, one per source entity          rebuildable from raw
  ↓  business logic: derive, aggregate, join
curated      facts and dimensions - the data product      rebuildable from staging
```

Why three layers and not two: raw answers *what did the source say*, staging
answers *what does that mean in typed columns*, curated answers *what does the
use case need*. A bug in the last step costs one `make transform`, not a
re-fetch — which matters because the API has a 10-requests-per-minute budget.

## Curated tables

### `curated.fact_match` — fact

> **Grain: one row represents one UEFA Champions League match.**

| Column | Type | Notes |
|---|---|---|
| `match_id` | BIGINT PK | business key from the source, stable across seasons |
| `season_id` | BIGINT | needed because the same competition changes format between seasons |
| `utc_kickoff`, `match_date` | TIMESTAMPTZ, DATE | `match_date` (month) is the partition key in BigQuery |
| `stage`, `matchday`, `status` | TEXT, INT, TEXT | source values |
| `is_finished`, `is_upcoming` | BOOLEAN | **derived from the kick-off time, not from `status`** — see below |
| `home_team_id`, `away_team_id` | BIGINT FK → `dim_team` | constraint: must differ |
| `home_goals`, `away_goals`, `goal_difference` | INT | measures; NULL until played |
| `outcome` | TEXT | `HOME_WIN` / `DRAW` / `AWAY_WIN` — the ML target label |

Two deliberate derivations:

* `is_upcoming` comes from `utc_kickoff > now()`, not from the status string.
  The source returns rows stored as `TIMED` when queried with
  `?status=SCHEDULED`, so a predicate on the status text silently returns
  nothing (evidence §7). A time comparison cannot drift with the API's
  vocabulary.
* `outcome` is computed from the goals rather than copied from
  `score.winner`, so the label can never contradict the numbers in its own row.
  A data-quality check enforces exactly that.

### `curated.fact_team_match_form` — fact

> **Grain: one row represents one team's participation in one match, with that
> team's form going into it.** Exactly two rows per match.

| Column | Notes |
|---|---|
| `match_id`, `team_id` | composite PK |
| `is_home`, `opponent_team_id` | the match seen from this team's side |
| `matches_considered` | 0–5: how many completed matches the window rests on |
| `wins_last_5`, `draws_last_5`, `losses_last_5` | constraint: must sum to `matches_considered` |
| `goals_scored_last_5`, `goals_conceded_last_5`, `goal_difference_last_5` | |
| `points_last_5` | 3·wins + draws |
| `days_since_last_match` | rest before this match |

**The point-in-time rule:** a row for match *M* and team *T* may only use
matches that were finished *before M's kick-off*. Nothing from *M*, nothing
later. That is what makes these columns usable as model features without
leaking the result being predicted, and it is enforced twice — by the `LIMIT 5`
window in [`230_fact_team_match_form.sql`](../sql/transform/230_fact_team_match_form.sql)
and by the `form_uses_no_future_matches` data-quality check.

**Why `matches_considered` is a column and not a footnote:** early in a season
it is 0 or 1, and the league phase has at most 8 matches per club. A five-match form
and a one-match form are not comparable, and a consumer that cannot see the
difference will compare them anyway.

*Scope:* Champions League matches only, for every club
([ADR-004](adr/ADR-004-champions-league-scope.md)).

### `curated.dim_team` — dimension

> **Grain: one row represents one team.**

Descriptive attributes only: name, short name, TLA, country, venue, crest.
Plus `has_domestic_coverage`, a boolean that records whether the club's
domestic league exists in our API tier. Descriptive only since ADR-004.

### `curated.dim_venue` — dimension

> **Grain: one row represents one club's home venue** (keyed by `team_id`).

Keyed by the club rather than a venue id because in the league phase every
match is played at the home club's venue, and the source identifies venues only
by (outdated) name. Coordinates, time zone, the OSM reference they came from
and `coordinates_status` (`RESOLVED` / `NOT_AVAILABLE`). Built from the stored
OpenStreetMap answers in `raw.osm_venues` via `staging.venues`
([evidence](evidence/weather.md#2-venues-why-the-apis-venue-fields-could-not-be-geocoded-blindly)).
A neutral-venue final would need a venue key of its own - not before May.

### `curated.fact_match_weather` — fact

> **Grain: one row represents one match.**

The forecast for the hour containing the kick-off, from the **newest forecast
fetched before kick-off** (`forecast_fetched_at < utc_kickoff`) that the run
could know (`ingestion_date <= logical date`) - the same point-in-time rule as
the form table, guarded twice (SQL and `weather_fetched_before_kickoff`).

Every match has a row, and `weather_status` says why values are absent:

| Status | Meaning |
|---|---|
| `AVAILABLE` | values present (a constraint enforces: values ⇔ AVAILABLE) |
| `NOT_YET_AVAILABLE` | kick-off beyond the 16-day horizon |
| `VENUE_UNKNOWN` | the home venue has no verified coordinates |
| `NOT_CAPTURED` | played before any forecast was fetched; cannot be recovered |
| `MISSING` | inside the horizon, no forecast - a pipeline gap, reported by a WARNING check |

`lead_days` (match date − forecast date) is kept because a 1-day forecast and a
14-day forecast are different quality; a model should know which it gets.

### `curated.fact_match_prediction` — fact

> **Grain: one row represents one match, one model version and one run date** -
> the model's HOME / DRAW / AWAY probabilities as of that run.

Model `form-poisson-v1` ([`240_fact_match_prediction.sql`](../sql/transform/240_fact_match_prediction.sql)):
goals per side are Poisson with rates built from the league's average home and
away goals and each team's attack and defence strength from its last-5 window,
both shrunk towards a prior. Every input is restricted to matches finished
*before the kick-off of the match being predicted* - the same point-in-time
rule as the form table - so a forecast computed today for a finished match is
still built from pre-match information. Whether it was *computed* before
kick-off is a separate fact, `is_pre_match`. A rerun of the same day replaces
that day's forecast; a new day adds one, so how the forecast moved towards
kick-off stays queryable and a comparison can pick the forecast that existed
when the odds were read. Constraint: the three probabilities sum to 1.

A deliberately simple baseline: it is the thing the odds are compared with,
not a claim to beat the market (backlog 12.2 is the real model).

### `curated.fact_bookmaker_odds` — fact

> **Grain: one row represents one odds change: one match, one bookmaker, one
> market, one distinct quote** (the bookmaker's timestamp plus the three
> prices), with the fetch interval `[first_seen_at, last_seen_at]` in which
> the pipeline observed it.

| Column | Notes |
|---|---|
| `bookmaker_key`, `bookmaker_title` | the platform, as the API names it |
| `market_key` | `h2h`: 1X2 on regular time incl. stoppage time |
| `source_updated_at` | when the bookmaker last changed the quote (its own clock) |
| `first_seen_at`, `last_seen_at` | first and latest fetch that showed exactly this quote |
| `home_price`, `draw_price`, `away_price` | decimal odds; NULL when not quoted |
| `is_complete` | false when fewer than three outcomes were quoted (suspended / partial) |
| `overround` | bookmaker margin: sum of implied probabilities − 1 |
| `home_prob_fair`, `draw_prob_fair`, `away_prob_fair` | implied probabilities with the margin removed, **always from the three prices of the same bookmaker at the same moment** |

Two timestamps per row on purpose: "what the bookmaker said and when" and
"when we looked" are different facts, and the comparison shows both.

**Views for consumers:** `curated.bookmaker_odds_latest` (newest quote per
match, bookmaker and market, with `is_current` = still carried by the latest
fetch), `curated.match_prediction_latest` (newest forecast per match and
model) and `curated.odds_comparison_latest` (both joined: model probability,
model odds = 1/p, market odds, fair probability and the deviation in
percentage points - a *model deviation*, not a betting edge).

### `curated.model_features` — view

> **Grain: one row represents one match** - the label plus the features that
> were known before kick-off.

[`011_model_features.sql`](../sql/schema/011_model_features.sql) joins
`fact_match` (label and teams), both sides of `fact_team_match_form`,
`fact_match_weather`, the newest baseline forecast and the newest market
probabilities into one row. **This is what a model would read**, and what the
dashboard shows. A view rather than a table, because it adds no logic of its
own: everything it selects is already point-in-time correct in the tables
underneath. `outcome` is NULL until the match has been played, which is how a
training set and the upcoming fixtures are told apart.

The snapshot table planned for the final milestone
(`curated.fact_match_snapshot`) adds the dimension this view cannot have: one
row per match *per day*.

### `curated.team_crest` — view

One row per team with a stored crest, selecting from `raw.team_crests` by the
team's current crest URL. A view, because there is nothing to transform.

## Staging tables

| Table | Grain |
|---|---|
| `staging.matches` | one row per match |
| `staging.teams` | one row per team in the current season |
| `staging.standings` | **one row per team per season per ingestion date** — a point-in-time snapshot, because the table changes after every matchday |
| `staging.venues` | one row per club, built from the stored OpenStreetMap answers (`raw.osm_venues`) by [`305_staging_venues.sql`](../sql/transform/305_staging_venues.sql) |
| `staging.weather_forecast` | **one row per venue per forecast hour per ingestion date** — every day's forecast is kept, so how a forecast evolved towards kick-off stays queryable |
| `staging.bookmaker_odds` | **one row per fetch, event, bookmaker, market and outcome** — a quoted price, with the bookmaker's own timestamp |
| `staging.odds_event_match` | one row per bookmaker event: the fixture it resolved to (kick-off time + name similarity + aliases), or `UNMATCHED` |

`staging.standings` is the one staging table whose grain includes the ingestion
date. That is intentional: it turns the league table into a time series and is
the seed for the match-snapshot idea in the final architecture.

## Operational tables

| Table | Grain |
|---|---|
| `raw.football_data` | one row per (source, endpoint, request parameters, ingestion date) — one API answer on one day |
| `raw.open_meteo` | one row per (endpoint, venue, ingestion date) — one forecast answer for one stadium on one day |
| `raw.odds_api` | one row per fetch — the array of events with every bookmaker's odds at that moment, plus the credits the API reported left |
| `raw.team_crests` | one row per crest URL — image bytes as received, fetched once |
| `raw.osm_venues` | one row per (club, ingestion date) — one OpenStreetMap answer for one stadium, plus our review verdict (`review_status`, `review_note`) next to the untouched payload |
| `meta.pipeline_runs` | one row per pipeline execution |
| `meta.dq_results` | one row per data-quality check per run |

Three read-only views on the raw zone
([`009_raw_planning_views.sql`](../sql/schema/009_raw_planning_views.sql),
[`010_raw_osm_venues.sql`](../sql/schema/010_raw_osm_venues.sql)) let the
ingestion plan its next questions without reading a table the transformation
built: `raw.match_calendar` (one row per match, from the newest stored football
payload), `raw.team_catalog` (one row per club) and `raw.venue_coordinates`
(the newest stadium coordinates per club, read by the weather source).

## Dimensional view

`fact_match`, `fact_team_match_form`, `fact_match_weather`,
`fact_match_prediction` and `fact_bookmaker_odds` are the facts; `dim_team`
and `dim_venue` the dimensions. The last two are the only facts with a time
axis below the day: they record versions (forecast per run, quote per change)
rather than a state. `dim_date` exists in the cloud model only, where the
date columns of three history tables join it; locally it would only add joins.

```
     dim_venue ─── dim_team
         |        /        \
fact_match_weather   fact_match   fact_team_match_form
         |              |                 |
         +------------ match_id ----------+
```

## What is not modelled, and why

* **No group dimension.** Since the 2024/25 format change `group` is null in
  every row (evidence §5). A textbook design would have produced a table that
  is empty for every current-season match.
* **No odds from football-data.org.** Its field carries a marketing message,
  not data; odds come from The Odds API instead ([ADR-005](adr/ADR-005-bookmaker-odds-source.md)).
* **No line-ups, injuries or player data.** Not available on the free tier.
  The snapshot table states what it holds and when it was known; features the
  source cannot deliver are absent, not imputed.

## The cloud warehouse (BigQuery, ADR-007)

The same model in BigQuery, plus the two tables the cloud was waiting for:
`dim_date` and the training table `fact_match_snapshot`. Four datasets, one per
zone - `<prefix>_raw`, `_staging`, `_curated`, `_meta` (prefix
`cl_intelligence` by default) - so a consumer can be given the curated zone and
nothing else. DDL: [`sql/bigquery/schema/`](../sql/bigquery/schema/); every
table's description states its grain, like `COMMENT ON TABLE` locally.

### Grain, role, partitioning, clustering

| Table | One row represents | Role | Partition | Cluster | Written by |
|---|---|---|---|---|---|
| `raw.football_data` | one football answer on one ingestion date | raw | `ingestion_date` | `endpoint` | load: swap one day |
| `raw.osm_venues` | one stadium answer per club and day | raw | `ingestion_date` | `team_id` | load |
| `raw.team_crests` | one stored crest URL (image in the bucket) | raw | `ingestion_date` | `team_id` | load |
| `raw.open_meteo` | one forecast answer per venue and day | raw | `ingestion_date` | `venue_team_id` | load |
| `raw.odds_api` | one odds fetch | raw | `ingestion_date` | `request_key` | load |
| `staging.matches` | one match, newest version | staging | – | `competition_code`, `match_id` | rebuild |
| `staging.teams` | one club, newest answer | staging | – | `team_id` | rebuild |
| `staging.standings` | one team, season and ingestion date | staging (history) | `ingestion_date` | `season_id`, `team_id` | rebuild |
| `staging.venues` | one club's home venue | staging | – | `team_id` | rebuild |
| `staging.weather_forecast` | one venue, forecast hour and ingestion date | staging (history) | `ingestion_date` | `venue_team_id`, `forecast_hour_utc` | rebuild |
| `staging.bookmaker_odds` | one quoted outcome of one fetch | staging | `DATE(fetched_at)` | `event_id`, `bookmaker_key` | rebuild |
| `staging.odds_event_match` | one bookmaker event and its fixture | staging | – | `event_id` | Python matcher |
| **`dim_team`** | one team | dimension | – | `team_id` | rebuild |
| **`dim_venue`** | one club home venue | dimension | – | `team_id` | rebuild |
| **`dim_date`** | one calendar day of every year with a match | dimension | – | – | rebuild |
| **`fact_match`** | one match - the label | fact | `match_date` (month) | `competition_code`, `home_team_id`, `away_team_id` | rebuild |
| **`fact_team_match_form`** | one team in one match, form going in | fact | `match_date` (month) | `team_id`, `match_id` | rebuild |
| **`fact_match_weather`** | one match - forecast or reason | fact | `match_date` (month) | `weather_status`, `match_id` | rebuild |
| **`fact_bookmaker_odds`** | one odds change per match, bookmaker, market | fact | `match_date` (month) | `match_id`, `bookmaker_key` | rebuild |
| **`fact_match_prediction`** | one match, model version and run date | fact (history) | `as_of_date` (day) | `match_id` | replace the run's partition |
| **`fact_match_snapshot`** | **one upcoming match per run date** | fact (history) - the training table | `snapshot_date` (day) | `days_to_kickoff`, `match_id` | replace the run's partition |
| `meta.pipeline_runs` | one run of one step for one logical date | operational | `logical_date` | `pipeline_name`, `status` | INSERT, then UPDATE |
| `meta.dq_results` | one check in one check run | operational | `DATE(checked_at)` | `check_name`, `severity` | INSERT |

Views: `model_features` (one row per match, as today), `training_snapshot`
(the snapshot plus the eventual label), `match_prediction_latest`,
`bookmaker_odds_latest`, `odds_comparison_latest`, `team_crest`.

Why these partitions:

* **Match facts by month of `match_date`.** The questions are "a season", "this
  month's fixtures", "one team's matches". A season spans about ten partitions;
  a day-partition would hold a handful of rows and multiply metadata for
  nothing. Clustering by competition and team prunes the rest within a month.
* **History by day.** `fact_match_prediction` and `fact_match_snapshot` gain a
  partition per run and are read "as of a day": each run replaces exactly its
  own partition, and "what did we know on D" reads one.
* **The snapshot clustered by `days_to_kickoff`.** The training question is
  "all matches, N days before kick-off" - a filter across every partition,
  which clustering prunes at block level.
* **Small tables not partitioned.** Dimensions and current-state staging stay
  far below the size where a partition saves a byte; clustering on the join key
  is enough.

### `curated.fact_match_snapshot` — fact, the training table

> **Grain: one row per match that had not kicked off at the run's scheduled
> moment (06:00 Zurich), per run date (`snapshot_date`).**

| Column group | Columns | Point-in-time rule |
|---|---|---|
| keys | `snapshot_date`, `snapshot_at`, `match_id`, `competition_code`, `season_id` | `snapshot_at` = 06:00 Zurich on `snapshot_date` |
| timing | `match_date`, `utc_kickoff`, `days_to_kickoff`, `hours_to_kickoff` | the horizon a model is trained at |
| as known | `stage`, `matchday`, `status_as_known`, `home_team_id`, `away_team_id` | newest answer stored on or before the day |
| form, both sides | `*_form_matches`, `*_form_wins/draws/losses/points`, `*_goals_scored/conceded_last_5`, `*_rest_days` | last 5 matches finished in that day's knowledge, before kick-off |
| weather | `weather_status`, `weather_lead_days`, `forecast_fetched_at`, `temperature_c`, `precipitation_*`, `wind_speed_kmh`, `weather_code` | newest forecast stored by the day, fetched before kick-off |
| market | `market_prob_home/draw/away`, `bookmaker_count`, `odds_seen_at` | each bookmaker's newest complete quote fetched by the end of the day, margin removed, averaged |

Every input is restricted to the lake as it was at the end of `snapshot_date`
- never today's current-state tables - so rebuilding an old partition from the
lake reproduces it. Four CRITICAL checks guard it: one row per match and day,
only matches still to come, form no larger than the matches played by the end
of that day, no forecast or odds fetched at or after kick-off.

The label is not stored here: it is known only later. `training_snapshot`
joins today's result (`label_outcome_90min`, `label_available`), so

```sql
SELECT * FROM `<project>.cl_intelligence_curated.training_snapshot`
WHERE days_to_kickoff = 7 AND label_available
```

is a training set of features exactly one week before kick-off.

### `curated.dim_date` — dimension

> **Grain: one row per calendar day of every year that has a match.**

`date_day`, `year`, `quarter`, `month`, `month_name`, `day_of_month`,
`iso_year`, `iso_week`, `day_of_week` (ISO, Monday = 1), `day_name`,
`is_weekend`, `season_label` (European season, July-June: `2026/27`) and
`match_count`. Joins `match_date`, `as_of_date` and `snapshot_date`, so
"weekend matches" or "training rows of the 2025/26 season" are a join, not
date arithmetic in every query.

## Multi-league training product (ADR-006)

The tables above are the Champions League model assessed at the midterm. The
multi-league work ([ADR-006](adr/ADR-006-multi-league-training-product.md),
[Architecture v0.3](architecture/architecture-v0.3.md)) keeps them and adds a
wider product for model training, `curated.match_training_features`, over
eight competitions. Its world-ranking fields are defined in
[world-ranking.md](world-ranking.md); the squad, coach and value context in
[team-context.md](team-context.md).

### Grains and joins

| Relation | Grain / role |
|---|---|
| raw.football_data | Provider, endpoint, request parameters and logical day; raw JSON + receipt time |
| raw.team_context_import | One immutable CSV file hash with original text and normalized rows |
| staging.matches | One provider match ID, typed fixture and separate 90-minute scores |
| staging.teams / curated.dim_team | One provider team ID; descriptive current attributes |
| staging.standings | Season, team, logical date; TOTAL tables only |
| staging.team_context_snapshot | One team observation from API or dated CSV |
| staging.team_player_snapshot | One player in one squad observation |
| curated.fact_match | One fixture; legacy result measures retained for dashboard compatibility |
| curated.match_team_history | Two appearances per fixture; indexed history and cumulative measures |
| curated.team_match_features | One team per fixture; 3/5/10 form, venue/competition form, season, H2H, load |
| curated.fact_match_team_context | One team per fixture; eligible squad, coach and value |
| curated.fact_match_weather | One fixture, forecast or explicit missing status |
| curated.fact_bookmaker_odds | One distinct bookmaker quote change for a fixture |
| curated.match_training_features | **One row per match: canonical data-science product** |
| curated.model_features | Legacy smaller dashboard view, not the canonical training contract |

Provider IDs link leagues, seasons and clubs. No fuzzy cross-provider player or
coach matching is used. A CSV must contain an explicit football-data.org team ID.
Coach IDs are namespaced.

### Feature families

Both teams have rolling 3/5/10 regular-time counts, wins/draws/losses, points,
goals, clean sheets, no-score counts, both-teams-scored and over-2.5 counts,
per-match rates; home/away and competition-specific last-five statistics;
within-competition season totals; prior five meetings; rest and 7/14/30-day load.
Difference columns compare the teams. Counts expose sample size; rates stay NULL
without observations.

Squad/coach/value, weather and odds are separate timestamp-constrained joins.
Their missingness is part of the product. Labels and audit fields are visibly
separated and excluded from the export feature list.

### Target and time

`label_outcome_90min` = HOME_WIN / DRAW / AWAY_WIN after 90 minutes plus stoppage
time. Extra time and shootouts are excluded. Unplayed or ambiguous fixtures have
NULL labels. Training code must filter labels explicitly.

History uses completed fixtures more than three hours before kickoff.
This completion proxy reconstructs prior results; it does not reconstruct their
original publication timestamps. Only ingested competitions contribute.

Observed context uses actual source availability/receipt time and validity.
A backfill run date never makes a current observation historical. Current team
names are identifiers/audit, not historical predictive attributes.

### Export contract

`manifest.json` declares target, feature_columns, identifier_columns,
audit_columns, label_columns, row counts, competitions, checksum and provenance.
`data_dictionary.json` exposes SQL types and column descriptions;
`coverage.json` exposes null counts for each field.
CSV columns retain SQL order; rows sort by UTC kickoff then match ID.

Use chronological splits. Do not random-split repeated team history, fit
preprocessing on the full dataset, or treat missing values as measured zero.
Fixed prediction-horizon snapshots and BigQuery partitioning remain planned.
