-- fact_team_match_form: each team's form going into each match.
-- Local twin: sql/transform/230_fact_team_match_form.sql.
--
-- The point-in-time rule, and the reason this table exists: the row for match
-- M and team T may only use matches finished strictly before M's kick-off -
-- nothing from M itself, nothing later. That keeps the result we want to
-- predict out of the features (no leakage).
--
-- PostgreSQL states the rule with a LATERAL look-back; BigQuery has no LATERAL,
-- so the same rule is a self-join: pair every appearance with the team's
-- finished appearances that kicked off earlier, keep the five most recent
-- (ROW_NUMBER), aggregate. Not a window over rows: a window counts rows, the
-- rule is about time and "finished", and unfinished matches must not count.
DELETE FROM {{ curated }}.fact_team_match_form WHERE TRUE;

INSERT INTO {{ curated }}.fact_team_match_form (
    match_id, team_id, match_date, is_home, opponent_team_id, matches_considered,
    wins_last_5, draws_last_5, losses_last_5, goals_scored_last_5, goals_conceded_last_5,
    goal_difference_last_5, points_last_5, days_since_last_match, computed_at
)
WITH appearances AS (
    -- One row per team per match: a match seen from each side.
    SELECT match_id, match_date, utc_kickoff, is_finished,
           home_team_id AS team_id, away_team_id AS opponent_team_id, TRUE AS is_home,
           home_goals AS goals_for, away_goals AS goals_against
    FROM {{ curated }}.fact_match
    UNION ALL
    SELECT match_id, match_date, utc_kickoff, is_finished,
           away_team_id, home_team_id, FALSE,
           away_goals, home_goals
    FROM {{ curated }}.fact_match
),
last_five AS (
    SELECT a.match_id, a.team_id,
           p.goals_for, p.goals_against, p.utc_kickoff AS prior_kickoff
    FROM appearances AS a
    JOIN appearances AS p
      ON p.team_id = a.team_id
     AND p.is_finished
     AND p.utc_kickoff < a.utc_kickoff          -- strictly before: the leakage guard
     AND p.goals_for IS NOT NULL
     AND p.goals_against IS NOT NULL
    WHERE TRUE
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY a.match_id, a.team_id ORDER BY p.utc_kickoff DESC
    ) <= 5
),
form AS (
    SELECT match_id, team_id,
           COUNT(*)                                AS matches_considered,
           COUNTIF(goals_for > goals_against)      AS wins,
           COUNTIF(goals_for = goals_against)      AS draws,
           COUNTIF(goals_for < goals_against)      AS losses,
           SUM(goals_for)                          AS goals_for,
           SUM(goals_against)                      AS goals_against,
           MAX(prior_kickoff)                      AS last_kickoff
    FROM last_five
    GROUP BY match_id, team_id
)
SELECT
    a.match_id,
    a.team_id,
    a.match_date,
    a.is_home,
    a.opponent_team_id,
    -- No earlier match: 0 everywhere, and matches_considered = 0 says so.
    IFNULL(f.matches_considered, 0),
    IFNULL(f.wins, 0),
    IFNULL(f.draws, 0),
    IFNULL(f.losses, 0),
    IFNULL(f.goals_for, 0),
    IFNULL(f.goals_against, 0),
    IFNULL(f.goals_for, 0) - IFNULL(f.goals_against, 0),
    IFNULL(f.wins, 0) * 3 + IFNULL(f.draws, 0),            -- league points: 3 / 1 / 0
    -- Whole days of rest since the previous match: complete 24-hour periods,
    -- like the local EXTRACT(DAY FROM interval), counted from seconds so no
    -- engine can count calendar-day boundaries instead. NULL when there was none.
    DIV(TIMESTAMP_DIFF(a.utc_kickoff, f.last_kickoff, SECOND), 86400),
    CURRENT_TIMESTAMP()
FROM appearances AS a
LEFT JOIN form AS f
       ON f.match_id = a.match_id AND f.team_id = a.team_id;
