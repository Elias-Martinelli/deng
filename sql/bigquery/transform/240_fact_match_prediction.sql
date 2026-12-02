-- fact_match_prediction: the baseline model's HOME / DRAW / AWAY probabilities,
-- stamped with the run date. Local twin: sql/transform/240_fact_match_prediction.sql
-- - the same model "form-poisson-v1", the same numbers.
--
-- Goals of each side are Poisson with
--     lambda_home = mu_home * attack_home * defence_away
--     lambda_away = mu_away * attack_away * defence_home
-- mu: the average home and away goals of matches finished before this match's
-- kick-off, shrunk towards a prior (1.55 / 1.25) with the weight of 20 matches.
-- attack / defence: the team's last-5 goals scored / conceded per match
-- (fact_team_match_form, already point-in-time), divided by the average and
-- shrunk towards 1 with the weight of 3 matches. The probabilities sum the
-- 0..10 x 0..10 score grid and are normalised.
--
-- A history table: this run replaces only its own partition (as_of_date =
-- the logical date), so how the forecast moved towards kick-off stays queryable.
DELETE FROM {{ curated }}.fact_match_prediction WHERE as_of_date = {{ logical_date }};

INSERT INTO {{ curated }}.fact_match_prediction (
    match_id, model_version, as_of_date, predicted_at, is_pre_match,
    home_prob, draw_prob, away_prob, expected_home_goals, expected_away_goals,
    home_matches_considered, away_matches_considered, league_matches_considered
)
WITH earlier AS (
    -- League totals from the matches finished before each match's kick-off.
    -- An inner range join, aggregated, then joined back on the key: BigQuery
    -- refuses an outer join whose condition has no equality.
    SELECT m.match_id,
           COUNT(*)          AS n,
           SUM(f.home_goals) AS home_goals,
           SUM(f.away_goals) AS away_goals
    FROM {{ curated }}.fact_match AS m
    JOIN {{ curated }}.fact_match AS f
      ON f.is_finished
     AND f.home_goals IS NOT NULL
     AND f.away_goals IS NOT NULL
     AND f.utc_kickoff < m.utc_kickoff          -- the leakage guard
    GROUP BY m.match_id
),
means AS (
    -- The first matchday has no earlier match: then the prior alone decides.
    SELECT m.match_id,
           IFNULL(e.n, 0) AS n,
           (IFNULL(e.home_goals, 0) + 20 * 1.55) / (IFNULL(e.n, 0) + 20) AS mu_home,
           (IFNULL(e.away_goals, 0) + 20 * 1.25) / (IFNULL(e.n, 0) + 20) AS mu_away
    FROM {{ curated }}.fact_match AS m
    LEFT JOIN earlier AS e ON e.match_id = m.match_id
),
strength AS (
    SELECT m.match_id, m.utc_kickoff, lg.n AS league_n, lg.mu_home, lg.mu_away,
           fh.matches_considered AS home_n,
           fa.matches_considered AS away_n,
           (lg.mu_home + lg.mu_away) / 2 AS mu_avg,
           fh.goals_scored_last_5   AS home_scored,
           fh.goals_conceded_last_5 AS home_conceded,
           fa.goals_scored_last_5   AS away_scored,
           fa.goals_conceded_last_5 AS away_conceded
    FROM {{ curated }}.fact_match AS m
    JOIN means AS lg ON lg.match_id = m.match_id
    JOIN {{ curated }}.fact_team_match_form AS fh
      ON fh.match_id = m.match_id AND fh.team_id = m.home_team_id
    JOIN {{ curated }}.fact_team_match_form AS fa
      ON fa.match_id = m.match_id AND fa.team_id = m.away_team_id
),
ratios AS (
    SELECT match_id, utc_kickoff, league_n, mu_home, mu_away, home_n, away_n,
           (home_scored + 3 * mu_avg) / ((home_n + 3) * mu_avg)   AS home_att,
           (home_conceded + 3 * mu_avg) / ((home_n + 3) * mu_avg) AS home_def,
           (away_scored + 3 * mu_avg) / ((away_n + 3) * mu_avg)   AS away_att,
           (away_conceded + 3 * mu_avg) / ((away_n + 3) * mu_avg) AS away_def
    FROM strength
),
rates AS (
    -- Clamped to 0.2..6 goals per match: a data error in the form window must
    -- not produce nonsense.
    SELECT match_id, utc_kickoff, league_n, home_n, away_n,
           LEAST(GREATEST(mu_home * home_att * away_def, 0.2), 6) AS lambda_home,
           LEAST(GREATEST(mu_away * away_att * home_def, 0.2), 6) AS lambda_away
    FROM ratios
),
goals AS (
    -- 0..10 goals with their factorials (BigQuery has no FACTORIAL()).
    SELECT g, CAST(f AS FLOAT64) AS factorial
    FROM UNNEST([1, 1, 2, 6, 24, 120, 720, 5040, 40320, 362880, 3628800]) AS f WITH OFFSET AS g
),
grid AS (
    -- P(home scores i) * P(away scores j). EXP(0 - x) rather than EXP(-x): the
    -- same number, and a form the BigQuery emulator parses as well.
    SELECT r.match_id, i.g AS home_goals, j.g AS away_goals,
           EXP(0 - r.lambda_home) * POW(r.lambda_home, i.g) / i.factorial
         * EXP(0 - r.lambda_away) * POW(r.lambda_away, j.g) / j.factorial AS p
    FROM rates AS r
    CROSS JOIN goals AS i
    CROSS JOIN goals AS j
),
outcome AS (
    SELECT match_id,
           SUM(IF(home_goals > away_goals, p, 0)) / SUM(p) AS home_prob,
           SUM(IF(home_goals = away_goals, p, 0)) / SUM(p) AS draw_prob,
           SUM(IF(home_goals < away_goals, p, 0)) / SUM(p) AS away_prob
    FROM grid
    GROUP BY match_id
)
SELECT
    r.match_id,
    'form-poisson-v1',
    {{ logical_date }},
    {{ now }},
    {{ now }} < r.utc_kickoff,
    CAST(ROUND(CAST(o.home_prob AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(o.draw_prob AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(o.away_prob AS BIGNUMERIC), 5) AS NUMERIC),
    CAST(ROUND(CAST(r.lambda_home AS BIGNUMERIC), 3) AS NUMERIC),
    CAST(ROUND(CAST(r.lambda_away AS BIGNUMERIC), 3) AS NUMERIC),
    r.home_n,
    r.away_n,
    r.league_n
FROM rates AS r
JOIN outcome AS o ON o.match_id = r.match_id;
