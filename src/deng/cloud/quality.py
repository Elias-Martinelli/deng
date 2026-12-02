"""Data-quality checks on the BigQuery warehouse (backlog 7.5).

The local checks (deng.quality.checks) in BigQuery's dialect, with the same
names, severities and meaning, plus the checks of the snapshot table that
only the cloud warehouse has. Each check is one query returning one row:
`observed` (what was measured, as text) and `passed`. All results of one run
are written to <prefix>_meta.dq_results in one statement, with one checked_at.

CRITICAL - the data product is wrong; the run fails (the orchestrator stops,
           the CLI exits 1). The transformation was a transaction, so the
           tables are consistent - consistently wrong, which is the point.
WARNING  - worth knowing, not worth failing the run for.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from deng.cloud.sql import literal, render
from deng.quality.checks import CRITICAL, WARNING

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CloudCheck:
    """One data-quality check against BigQuery."""

    name: str
    target: str
    severity: str
    sql: str
    description: str


@dataclass
class CloudCheckResult:
    """Outcome of one check."""

    check: CloudCheck
    passed: bool
    observed: str

    @property
    def is_blocking(self) -> bool:
        """True when this failure must fail the run."""
        return not self.passed and self.check.severity == CRITICAL


def _count(where: str) -> str:
    """The common shape: count the offending rows, pass when there are none."""
    return f"SELECT CAST(COUNT(*) AS STRING) AS observed, COUNT(*) = 0 AS passed FROM {where}"


# Every finished match seen from each side - joined on team_id with an equality,
# because BigQuery refuses an outer join whose condition has none.
FINISHED_APPEARANCES = """(
            SELECT match_id, utc_kickoff, home_team_id AS team_id
            FROM {{ curated }}.fact_match WHERE is_finished
            UNION ALL
            SELECT match_id, utc_kickoff, away_team_id
            FROM {{ curated }}.fact_match WHERE is_finished)"""


CHECKS: tuple[CloudCheck, ...] = (
    CloudCheck(
        "fact_match_not_empty",
        "curated.fact_match",
        CRITICAL,
        "SELECT CAST(COUNT(*) AS STRING) AS observed, COUNT(*) > 0 AS passed "
        "FROM {{ curated }}.fact_match",
        "A run that produces no matches has silently failed upstream.",
    ),
    CloudCheck(
        "match_id_unique",
        "curated.fact_match",
        CRITICAL,
        _count(
            "(SELECT match_id FROM {{ curated }}.fact_match GROUP BY match_id HAVING COUNT(*) > 1)"
        ),
        "The business key must identify exactly one row.",
    ),
    CloudCheck(
        "no_match_lost_in_transformation",
        "staging.matches -> curated.fact_match",
        CRITICAL,
        """
        SELECT CONCAT(CAST(s.n AS STRING), ' staged / ', CAST(c.n AS STRING), ' curated')
                   AS observed,
               s.n = c.n AS passed
        FROM (SELECT COUNT(*) AS n FROM {{ staging }}.matches) AS s,
             (SELECT COUNT(*) AS n FROM {{ curated }}.fact_match) AS c
        """,
        "Every staged match reaches the curated layer; a gap means a team is missing "
        "from dim_team.",
    ),
    CloudCheck(
        "teams_differ",
        "curated.fact_match",
        CRITICAL,
        _count("{{ curated }}.fact_match WHERE home_team_id = away_team_id"),
        "A team cannot play itself.",
    ),
    CloudCheck(
        "finished_matches_have_an_outcome",
        "curated.fact_match",
        CRITICAL,
        _count("{{ curated }}.fact_match WHERE is_finished AND outcome IS NULL"),
        "A finished match without a result would break the ML target label.",
    ),
    CloudCheck(
        "outcome_matches_the_goals",
        "curated.fact_match",
        CRITICAL,
        _count(
            """{{ curated }}.fact_match
            WHERE outcome IS NOT NULL
              AND outcome != CASE WHEN home_goals > away_goals THEN 'HOME_WIN'
                                  WHEN home_goals < away_goals THEN 'AWAY_WIN'
                                  ELSE 'DRAW' END"""
        ),
        "The label must agree with the numbers in the same row.",
    ),
    CloudCheck(
        "goals_are_plausible",
        "curated.fact_match",
        WARNING,
        _count(
            "{{ curated }}.fact_match "
            "WHERE home_goals > 15 OR away_goals > 15 OR home_goals < 0 OR away_goals < 0"
        ),
        "Above 15 goals for one side is almost certainly a parsing error, not a game.",
    ),
    CloudCheck(
        "every_match_has_two_form_rows",
        "curated.fact_team_match_form",
        CRITICAL,
        _count(
            "(SELECT match_id FROM {{ curated }}.fact_team_match_form "
            "GROUP BY match_id HAVING COUNT(*) != 2)"
        ),
        "The form table's grain is one row per team per match - exactly two per match.",
    ),
    CloudCheck(
        "form_counts_add_up",
        "curated.fact_team_match_form",
        CRITICAL,
        _count(
            "{{ curated }}.fact_team_match_form "
            "WHERE wins_last_5 + draws_last_5 + losses_last_5 != matches_considered"
        ),
        "wins + draws + losses = matches_considered - the source's own aggregates fail this.",
    ),
    CloudCheck(
        "form_uses_no_future_matches",
        "curated.fact_team_match_form",
        CRITICAL,
        _count(
            f"""(
            SELECT f.match_id, f.team_id
            FROM {{{{ curated }}}}.fact_team_match_form AS f
            JOIN {{{{ curated }}}}.fact_match AS m ON m.match_id = f.match_id
            LEFT JOIN {FINISHED_APPEARANCES} AS p
                   ON p.team_id = f.team_id AND p.utc_kickoff < m.utc_kickoff
            GROUP BY f.match_id, f.team_id
            HAVING ANY_VALUE(f.matches_considered) > COUNT(p.match_id))"""
        ),
        "Leakage guard: no form may count more matches than the team had finished before "
        "kick-off - recomputed independently of the SQL that builds the table.",
    ),
    CloudCheck(
        "form_window_is_well_populated",
        "curated.fact_team_match_form",
        WARNING,
        """
        SELECT CONCAT(CAST(ROUND(100 * COUNTIF(matches_considered >= 3)
                                 / NULLIF(COUNT(*), 0), 1) AS STRING),
                      '% with >= 3 matches') AS observed,
               IFNULL(AVG(matches_considered) >= 3, FALSE) AS passed
        FROM {{ curated }}.fact_team_match_form
        """,
        "Early in a season most teams have fewer than 5 completed matches - informational.",
    ),
    CloudCheck(
        "dim_team_complete",
        "curated.dim_team",
        CRITICAL,
        _count(
            """(SELECT home_team_id AS team_id FROM {{ curated }}.fact_match
                UNION DISTINCT
                SELECT away_team_id FROM {{ curated }}.fact_match) AS referenced
            WHERE referenced.team_id NOT IN (SELECT team_id FROM {{ curated }}.dim_team)"""
        ),
        "Every team referenced by a match exists in the dimension.",
    ),
    CloudCheck(
        "every_match_has_a_weather_row",
        "curated.fact_match_weather",
        CRITICAL,
        _count(
            "{{ curated }}.fact_match AS m "
            "WHERE m.match_id NOT IN (SELECT match_id FROM {{ curated }}.fact_match_weather)"
        ),
        "Every match has a weather row - with values or with the reason there are none.",
    ),
    CloudCheck(
        "weather_fetched_before_kickoff",
        "curated.fact_match_weather",
        CRITICAL,
        _count(
            "{{ curated }}.fact_match_weather AS w "
            "JOIN {{ curated }}.fact_match AS m ON m.match_id = w.match_id "
            "WHERE w.weather_status = 'AVAILABLE' AND w.forecast_fetched_at >= m.utc_kickoff"
        ),
        "Leakage guard: no forecast used for a match was fetched at or after its kick-off.",
    ),
    CloudCheck(
        "weather_values_plausible",
        "curated.fact_match_weather",
        CRITICAL,
        _count(
            """{{ curated }}.fact_match_weather
            WHERE weather_status = 'AVAILABLE'
              AND (temperature_c NOT BETWEEN -40 AND 50 OR precipitation_mm < 0
                   OR precipitation_probability NOT BETWEEN 0 AND 100
                   OR wind_speed_kmh NOT BETWEEN 0 AND 250)"""
        ),
        "Outside -40..50 °C, >= 0 mm, 0..100 %, 0..250 km/h the unpacking is wrong.",
    ),
    CloudCheck(
        "no_forecast_missing_inside_horizon",
        "curated.fact_match_weather",
        WARNING,
        "SELECT CONCAT(CAST(COUNT(*) AS STRING), ' match(es) MISSING') AS observed, "
        "COUNT(*) = 0 AS passed FROM {{ curated }}.fact_match_weather "
        "WHERE weather_status = 'MISSING'",
        "A gap inside the 16-day horizon means a failed or skipped weather run.",
    ),
    CloudCheck(
        "every_team_has_a_venue_row",
        "curated.dim_venue",
        WARNING,
        "SELECT CONCAT(CAST(COUNT(*) AS STRING), ' team(s) without a venue row') AS observed, "
        "COUNT(*) = 0 AS passed FROM {{ curated }}.dim_team "
        "WHERE team_id NOT IN (SELECT team_id FROM {{ curated }}.dim_venue)",
        "Every club has a venue row - resolved or with a stored reason.",
    ),
    CloudCheck(
        "prediction_for_every_match",
        "curated.fact_match_prediction",
        CRITICAL,
        "SELECT CONCAT(CAST(COUNT(*) AS STRING), ' match(es) without a forecast') AS observed, "
        "COUNT(*) = 0 AS passed FROM {{ curated }}.fact_match "
        "WHERE match_id NOT IN (SELECT match_id FROM {{ curated }}.match_prediction_latest)",
        "Every match has a current model forecast; a missing one is a transformation bug.",
    ),
    CloudCheck(
        "prediction_probabilities_sum_to_one",
        "curated.fact_match_prediction",
        CRITICAL,
        _count(
            "{{ curated }}.fact_match_prediction "
            "WHERE ABS(home_prob + draw_prob + away_prob - 1) >= 0.001"
        ),
        "HOME + DRAW + AWAY = 1 within rounding.",
    ),
    CloudCheck(
        "odds_fair_probabilities_sum_to_one",
        "curated.fact_bookmaker_odds",
        CRITICAL,
        _count(
            """{{ curated }}.fact_bookmaker_odds
            WHERE (is_complete AND ABS(home_prob_fair + draw_prob_fair + away_prob_fair - 1)
                   >= 0.001)
               OR (NOT is_complete AND home_prob_fair IS NOT NULL)"""
        ),
        "Fair probabilities of a complete quote add up to 1; an incomplete quote has none.",
    ),
    CloudCheck(
        "odds_prices_plausible",
        "curated.fact_bookmaker_odds",
        WARNING,
        _count(
            """{{ curated }}.fact_bookmaker_odds
            WHERE home_price NOT BETWEEN 1.01 AND 1000 OR draw_price NOT BETWEEN 1.01 AND 1000
               OR away_price NOT BETWEEN 1.01 AND 1000 OR overround NOT BETWEEN -0.02 AND 0.30"""
        ),
        "Decimal prices 1.01..1000 and a margin of -2 %..30 %.",
    ),
    CloudCheck(
        "odds_events_resolved_to_fixtures",
        "staging.odds_event_match",
        WARNING,
        """
        SELECT CONCAT(
                   ARRAY_TO_STRING(ARRAY(
                       SELECT CONCAT(home_team_name, ' vs ', away_team_name)
                       FROM {{ staging }}.odds_event_match
                       WHERE match_id IS NULL
                       ORDER BY commence_time), '; '),
                   ' (', CAST(COUNTIF(match_id IS NULL) AS STRING), ' unmatched)') AS observed,
               COUNTIF(match_id IS NULL) = 0 AS passed
        FROM {{ staging }}.odds_event_match
        """,
        "An unmatched event needs an alias in data/reference/bookmaker_team_aliases.csv.",
    ),
    CloudCheck(
        "odds_fresh_before_kickoff",
        "raw.odds_api",
        WARNING,
        """
        SELECT IFNULL(CONCAT('newest fetch ', FORMAT_TIMESTAMP('%Y-%m-%d %H:%M', MAX(ingested_at))),
                      'no fetch yet') AS observed,
               IFNULL(
                   NOT EXISTS (SELECT 1 FROM {{ curated }}.fact_match
                               WHERE NOT is_finished
                                 AND utc_kickoff BETWEEN {{ now }}
                                                     AND TIMESTAMP_ADD({{ now }}, INTERVAL 24 HOUR))
                   OR MAX(ingested_at) > TIMESTAMP_SUB({{ now }}, INTERVAL 24 HOUR),
                   FALSE) AS passed
        FROM {{ raw }}.odds_api
        """,
        "When a match kicks off within 24 h, the newest odds fetch is younger than 24 h.",
    ),
    CloudCheck(
        "every_team_has_a_crest",
        "curated.team_crest",
        WARNING,
        "SELECT CONCAT(CAST(COUNT(*) AS STRING), ' team(s) without a crest') AS observed, "
        "COUNT(*) = 0 AS passed FROM {{ curated }}.dim_team "
        "WHERE team_id NOT IN (SELECT team_id FROM {{ curated }}.team_crest)",
        "Without a stored crest a viewer shows the three-letter code - cosmetic.",
    ),
    # --- the training snapshot (cloud only) ------------------------------------
    CloudCheck(
        "snapshot_one_row_per_match_and_day",
        "curated.fact_match_snapshot",
        CRITICAL,
        _count(
            "(SELECT snapshot_date, match_id FROM {{ curated }}.fact_match_snapshot "
            "GROUP BY snapshot_date, match_id HAVING COUNT(*) > 1)"
        ),
        "The snapshot's grain: one row per match per snapshot date.",
    ),
    CloudCheck(
        "snapshot_only_upcoming_matches",
        "curated.fact_match_snapshot",
        CRITICAL,
        _count(
            "{{ curated }}.fact_match_snapshot "
            "WHERE utc_kickoff <= snapshot_at OR days_to_kickoff < 0"
        ),
        "A snapshot row describes a match that had not kicked off at the snapshot moment.",
    ),
    CloudCheck(
        "snapshot_form_known_on_snapshot_day",
        "curated.fact_match_snapshot",
        CRITICAL,
        _count(
            f"""(
            SELECT s.snapshot_date, s.match_id
            FROM {{{{ curated }}}}.fact_match_snapshot AS s
            LEFT JOIN {FINISHED_APPEARANCES} AS p
                   ON p.team_id = s.home_team_id
                  AND p.utc_kickoff < s.utc_kickoff
                  AND p.utc_kickoff < TIMESTAMP(DATE_ADD(s.snapshot_date, INTERVAL 1 DAY),
                                                'Europe/Zurich')
            GROUP BY s.snapshot_date, s.match_id
            HAVING ANY_VALUE(s.home_form_matches) > COUNT(p.match_id))"""
        ),
        "Leakage guard: a snapshot's form counts only matches played by the end of its "
        "snapshot day - a snapshot built from later knowledge would fail this.",
    ),
    CloudCheck(
        "snapshot_features_before_kickoff",
        "curated.fact_match_snapshot",
        CRITICAL,
        _count(
            "{{ curated }}.fact_match_snapshot "
            "WHERE forecast_fetched_at >= utc_kickoff OR odds_seen_at >= utc_kickoff "
            "OR weather_lead_days < 0"
        ),
        "Leakage guard: no forecast or odds in a snapshot were fetched at or after kick-off.",
    ),
    CloudCheck(
        "snapshot_written_for_the_day",
        "curated.fact_match_snapshot",
        WARNING,
        """
        SELECT CONCAT(CAST(s.n AS STRING), ' snapshot row(s) for ',
                      CAST({{ logical_date }} AS STRING), ', ', CAST(u.n AS STRING),
                      ' upcoming match(es)') AS observed,
               s.n = u.n AS passed
        FROM (SELECT COUNT(*) AS n FROM {{ curated }}.fact_match_snapshot
              WHERE snapshot_date = {{ logical_date }}) AS s,
             (SELECT COUNT(*) AS n FROM {{ curated }}.fact_match
              WHERE NOT is_finished AND utc_kickoff > {{ snapshot_at }}) AS u
        """,
        "Today's partition holds every match still to come. WARNING: a backfilled day is "
        "compared with today's fixture list, which may have changed since.",
    ),
)


def run_checks(warehouse, logical_date: date, run_id: str | None = None) -> list[CloudCheckResult]:
    """Execute every check, persist the results in one INSERT, return them."""
    values = warehouse.clock(logical_date)
    results: list[CloudCheckResult] = []
    for check in CHECKS:
        rows = warehouse.query(render(check.sql, values))
        # No row means "could not measure", never "measured and fine".
        row = rows[0] if rows else None
        passed = bool(row["passed"]) if row and row["passed"] is not None else False
        observed = "" if row is None or row["observed"] is None else str(row["observed"])
        results.append(CloudCheckResult(check=check, passed=passed, observed=observed))
        log = logger.info if passed else logger.warning
        log("dq %s [%s] %s: %s", check.name, check.severity, "PASS" if passed else "FAIL", observed)

    # One checked_at for the whole run - the real time, also during a replay:
    # it records when the check ran, not what day it judged.
    checked_at = datetime.now(timezone.utc)
    rows_sql = ",\n".join(
        "("
        + ", ".join(
            literal(v)
            for v in (
                run_id,
                checked_at,
                r.check.name,
                r.check.target,
                r.check.severity,
                r.passed,
                r.observed,
                r.check.description,
            )
        )
        + ")"
        for r in results
    )
    warehouse.query(
        f"INSERT INTO {warehouse.datasets.references()['meta']}.dq_results "
        "(run_id, checked_at, check_name, target, severity, passed, observed, details) "
        f"VALUES\n{rows_sql}"
    )
    return results
