# ADR-008 — How many past seasons the model gets

Status: ACCEPTED, 2 December 2026. Backlog 1.8 and 1.11, issue #112.

## Context

`FOOTBALL_DATA_SEASONS` (backlog 1.9) decides which finished seasons are
fetched once and kept in the raw zone. Until now the value was a guess: the
README said "the API lists 47 seasons, so this is a dial, not a ceiling", and
the defaults disagreed (`2023,2024` in the README, `2023,2024,2025` in
`.env.example` and `make dataset`). The final milestone needs a justified number,
measured rather than assumed.

Two questions decide it: how far back does our access actually reach, and does
a model get better with more seasons?

## Measurements

All on 2 December 2026 with the project's free football-data.org key. Raw
output: [evidence](../evidence/season-learning-curve-2026-12-02.md).

**1. How far back the free tier serves (backlog 1.8).** One
`/competitions/<code>/matches?season=<year>` request per competition and year:

| Season start | CL | PL | BL1 | PD | SA | FL1 | DED | PPL |
|---|---|---|---|---|---|---|---|---|
| 2023 – 2026 | 200 | 200 | 200 | 200 | 200 | 200 | 200 | 200 |
| 2022 | 403 | 403 | 403 | 403 | 403 | 403 | 403 | 403 |

2023 and 2026 were probed directly for every competition, 2024 and 2025 fetched
by `make dataset` for all eight; PL was probed further back, and 2021 and 2020
answer 403 as well. The 403 says *"The
resource you are looking for is restricted and apparently not within your
permissions"*. The 47 seasons that `/competitions/CL` lists are the provider's
catalogue, not our access: **the free tier ends at 2023/24.** Older seasons
need a paid plan.

**2. Does a second season help?** The fixed baseline of
[`model_baseline.py`](../../src/deng/model_baseline.py) (multinomial logistic
regression, 32 features, C=1, no tuning), trained on one or two past seasons
and scored on the same 2,552 matches of 2025/26, eight competitions
([`scripts/season_learning_curve.py`](../../scripts/season_learning_curve.py)):

| Training seasons | Train rows | Log loss | Brier | Accuracy |
|---|---:|---:|---:|---:|
| 2024/25 | 2,551 | 1.0450 | 0.6215 | 50.55% |
| 2023/24 + 2024/25 | 5,040 | **1.0309** | **0.6153** | 50.71% |
| class prior (reference) | – | 1.0709 | 0.6477 | – |

The second season lowers the log loss by **0.0141**, 95% interval
**[+0.0080, +0.0206]** (paired bootstrap over the test matches, 2,000
resamples): every resample favours two seasons. The two-season row reproduces
the October evaluation (1.0313) on data fetched two months later.

**3. The oldest season is also warm-up.** Form features look back ten matches,
and nothing before 2023 is ingested. Matches with ten prior matches for both
teams: 71% in 2023/24, 90% in 2024/25, 93% in 2025/26. Trained on 2023/24 alone
and scored on 2024/25, the model beats the prior on Brier (0.6358 vs 0.6491) but
not on log loss (1.1055 vs 1.0724): cold-start rows make it overconfident on a
few matches. The first season is worth less as training data than the later
ones, but it is what makes the later ones' features complete.

**4. Cost.** One season is two requests per competition (matches, teams),
fetched **once**: 16 requests and about 3.6 MB of JSON for eight competitions
(0.7 MB as stored by PostgreSQL). The whole `make dataset` - three past seasons
plus the current one - was 80 requests in 11 min 20 s at the free tier's pace,
and gives 10,103 matches, 8,512 of them with a 90-minute label.

## Decision

**`FOOTBALL_DATA_SEASONS=2023,2024,2025`: every finished season the free tier
serves, for the Champions League path and the eight-league product alike.**
The daily run keeps fetching only the current season; the past seasons are
served from the raw zone and never asked again
(`FOOTBALL_DATA_REFRESH_HISTORY=true` to ask for corrections).

Why this number:

* More labelled history measurably helps (measurement 2), and nothing measured
  so far says the gain stops at two seasons.
* 2023 is the floor of our access (measurement 1). Going further back means a
  paid plan, which no measurement justifies yet and ADR-004 rules out.
* The oldest season doubles as feature history for the rest (measurement 3),
  so dropping it would cost more than its own rows.
* It costs 48 requests once (measurement 4) - about five minutes, one time.
* The raw zone keeps a season forever (ADR-003). If the free window moves
  forward, the seasons already fetched stay in our archive - one more reason to
  fetch them now rather than when they are needed.

## Alternatives considered

* **Current season only** (the daily default before): 144 CL matches, 18 with a
  label on the sample day. Not a training set.
* **Two seasons (`2023,2024`)**, the README's earlier example: leaves 2025/26,
  the most recent complete season, out of training - the one closest to what
  a model would be used on.
* **All 47 listed seasons**: not available on the free tier; would need a paid
  plan and a check that pre-2024 Champions League formats are comparable.

## Consequences

* README, `.env.example` and `make dataset` now name the same value.
* Whether a third training season still helps can only be measured once a
  later season is complete: after 2026/27 (June 2027), train on 2023–2025 and on
  2024–2025, score both on 2026/27 with `scripts/season_learning_curve.py`.
* The evaluation uses one fixed model; a stronger model may need more or fewer
  seasons. The script is there to re-ask the question, not to settle it forever.
