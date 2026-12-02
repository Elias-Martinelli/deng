-- fact_match from staging.matches. Local twin: sql/transform/220_fact_match.sql.
--
-- Derived here rather than copied:
--   is_upcoming  from the kick-off time and the pipeline clock ({{ now }}), not
--                from `status`: ?status=SCHEDULED returns rows stored as TIMED.
--   outcome      HOME_WIN / DRAW / AWAY_WIN from the goals, not score.winner, so
--                the label can never contradict the numbers in its own row.
--   outcome_90min the same from the regular-time score: the label a model of
--                "the result after 90 minutes" needs (ADR-006).
DELETE FROM {{ curated }}.fact_match WHERE TRUE;

INSERT INTO {{ curated }}.fact_match (
    match_id, competition_code, season_id, utc_kickoff, match_date, stage, matchday, status,
    is_finished, is_upcoming, home_team_id, away_team_id, home_goals, away_goals,
    goal_difference, outcome, home_goals_90min, away_goals_90min, outcome_90min, updated_at
)
SELECT
    m.match_id,
    m.competition_code,
    m.season_id,
    m.utc_kickoff,
    m.match_date,
    m.stage,
    m.matchday,
    m.status,
    m.status = 'FINISHED',
    m.status != 'FINISHED' AND m.utc_kickoff > {{ now }},
    m.home_team_id,
    m.away_team_id,
    m.home_goals,
    m.away_goals,
    -- NULL, not 0, before the match: "no result yet" is not a draw.
    m.home_goals - m.away_goals,
    CASE
        WHEN m.home_goals IS NULL OR m.away_goals IS NULL THEN NULL
        WHEN m.home_goals > m.away_goals THEN 'HOME_WIN'
        WHEN m.home_goals < m.away_goals THEN 'AWAY_WIN'
        ELSE 'DRAW'
    END,
    m.home_goals_90min,
    m.away_goals_90min,
    CASE
        WHEN m.status != 'FINISHED' OR m.home_goals_90min IS NULL OR m.away_goals_90min IS NULL
            THEN NULL
        WHEN m.home_goals_90min > m.away_goals_90min THEN 'HOME_WIN'
        WHEN m.home_goals_90min < m.away_goals_90min THEN 'AWAY_WIN'
        ELSE 'DRAW'
    END,
    CURRENT_TIMESTAMP()
FROM {{ staging }}.matches AS m
-- Referential integrity by construction: a match whose team is missing from
-- dim_team is left out and reported by a data-quality check, not half-joined.
WHERE m.home_team_id IN (SELECT team_id FROM {{ curated }}.dim_team)
  AND m.away_team_id IN (SELECT team_id FROM {{ curated }}.dim_team);
