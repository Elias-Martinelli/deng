# Evidence: how many past seasons (backlog 1.8, 1.11)

Recorded on **2 December 2026** with the project's free football-data.org key,
in a fresh cloud container, on commit `a79f33b` plus the `--train-from` option
of this change. The decision built on it: [ADR-008](../adr/ADR-008-training-seasons.md).

## 1. How far back the free tier serves

One `GET /v4/competitions/<code>/matches?season=<year>` per line; HTTP status,
then `resultSet.count`:

```text
PL 2025 200 380      X-Requests-Available-Minute: 9
PL 2024 200 380      X-Requests-Available-Minute: 9
PL 2023 200 380      X-Requests-Available-Minute: 8
PL 2022 403          The resource you are looking for is restricted and apparently not within your permissions.
PL 2021 403          (same)
PL 2020 403          (same)
CL 2026 200 144      CL 2023 200 125      CL 2022 403
BL1 2026 200 306     BL1 2023 200 306     BL1 2022 403
PD 2026 200 380      PD 2023 200 380      PD 2022 403
SA 2026 200 380      SA 2023 200 380      SA 2022 403
FL1 2026 200 306     FL1 2023 200 306     FL1 2022 403
DED 2026 200 306     DED 2023 200 306     DED 2022 403
PPL 2026 200 306     PPL 2023 200 306     PPL 2022 403
```

The free tier serves 2023/24 to the current season, for all eight competitions.
The 47 seasons listed by `/competitions/CL` are the catalogue, not our access.

## 2. The dataset

```bash
make init
make dataset      # 8 competitions, FOOTBALL_DATA_SEASONS=2023,2024,2025, transform, dq, export
```

```text
data quality: 28/31 checks passed
export: 10103 matches, 304 columns -> data/processed/matches-20261202T135949220364Z
real    11m20.412s
```

80 requests: 8 competitions × (4 daily endpoints + 2 per past season × 3).
The three WARNINGs are expected for a football-only build: no venue rows, no
crests and no odds fetch (`make dataset` runs `ingest --only football`).
0 CRITICAL failures.

Raw zone per season (PostgreSQL, `raw.football_data`):

| Season | Requests | JSON | Stored (JSONB, compressed) |
|---|---:|---:|---:|
| 2023 | 16 | 3.7 MB | 691 KB |
| 2024 | 16 | 3.7 MB | 694 KB |
| 2025 | 16 | 3.6 MB | 693 KB |
| current (daily endpoints) | 32 | 3.5 MB | 600 KB |

10,103 matches, 8,512 with a 90-minute label (7,985 on 3 October).

## 3. The learning curve

```bash
.venv/bin/python -m pip install -e ".[ml]"
.venv/bin/python scripts/season_learning_curve.py \
  --dataset data/processed/matches-20261202T135949220364Z/matches.csv.gz \
  --output docs/evidence/season-learning-curve-2026-12-02.json
```

```text
test 2025/26, train 2024/25            train  2551  test  2552  log loss 1.0450 (prior 1.0714)  accuracy 0.5055
test 2025/26, train 2023/24-2024/25    train  5040  test  2552  log loss 1.0309 (prior 1.0709)  accuracy 0.5071
test 2024/25, train 2023/24            train  2489  test  2551  log loss 1.1055 (prior 1.0724)  accuracy 0.5088
second season: log-loss gain +0.0141, 95% CI [+0.0080, +0.0206]
```

Full metrics (Brier, macro-F1, confusion matrices, the bootstrap):
[`season-learning-curve-2026-12-02.json`](season-learning-curve-2026-12-02.json),
dataset SHA-256 `4b69414c…8c4f31`.

Feature completeness per season (both teams with ten prior matches in the
ingested history):

| Season | Matches | Share with ten prior matches, both teams |
|---|---:|---:|
| 2023/24 | 2,489 | 71.0% |
| 2024/25 | 2,553 | 90.4% |
| 2025/26 | 2,553 | 93.1% |

## Reading it

* Two training seasons beat one on the identical test matches, and the
  bootstrap interval excludes zero.
* The two-season run reproduces the 15 October evaluation (5,040 / 2,552 rows,
  log loss 1.0313 then, 1.0309 now) on data fetched again seven weeks later.
* One season of 2023/24 is a weak training set: Brier better than the prior,
  log loss worse. Its matches start without history, because nothing earlier is
  ingested - the oldest season is warm-up for the features of the next.
* A third training season cannot be scored yet: that needs a complete test
  season after 2025/26, i.e. 2026/27 in June 2027.

## 4. The SQL baseline on the same test matches (backlog 12.2)

`curated.fact_match_prediction` holds the dashboard's `form-poisson-v1`
forecast for every match, each input restricted to matches finished before that
match's kick-off. Scored against the 90-minute result of the same 2,552 matches
of 2025/26 the logistic baseline was tested on:

```sql
WITH t AS (
  SELECT p.home_prob::float h, p.draw_prob::float d, p.away_prob::float a,
         f.label_outcome_90min y, f.competition_code c
  FROM curated.fact_match_prediction p
  JOIN curated.match_training_features f USING (match_id)
  WHERE f.utc_kickoff >= '2025-07-01' AND f.utc_kickoff < '2026-07-01'
    AND f.label_outcome_90min IS NOT NULL AND p.model_version = 'form-poisson-v1')
SELECT CASE WHEN grouping(c) = 1 THEN 'ALL' ELSE c END comp, count(*),
  round(avg(-ln(CASE y WHEN 'HOME_WIN' THEN h WHEN 'DRAW' THEN d ELSE a END))::numeric, 4) log_loss,
  round(avg((h-(y='HOME_WIN')::int)^2 + (d-(y='DRAW')::int)^2 + (a-(y='AWAY_WIN')::int)^2)::numeric, 4) brier,
  round(avg(((CASE WHEN h>=d AND h>=a THEN 'HOME_WIN' WHEN a>=d THEN 'AWAY_WIN' ELSE 'DRAW' END) = y)::int)::numeric, 4) acc
FROM t GROUP BY ROLLUP(c) ORDER BY 1;
```

```text
 comp | count | log_loss | brier  |  acc
------+-------+----------+--------+--------
 ALL  |  2552 |   1.0478 | 0.6296 | 0.4784
 CL   |   189 |   1.0288 | 0.6126 | 0.4921
 PL   |   380 |   1.0703 | 0.6479 | 0.4632
 ...  (BL1 1.0541, DED 1.0620, FL1 1.0711, PD 1.0454, PPL 0.9925, SA 1.0467)
```

| Model, test 2025/26 (2,552 matches) | Log loss | Brier | Accuracy |
|---|---:|---:|---:|
| class prior of the training seasons | 1.0709 | 0.6477 | – |
| `form-poisson-v1` (SQL, no training) | 1.0478 | 0.6296 | 47.84% |
| logistic regression, two training seasons | **1.0309** | **0.6153** | **50.71%** |

The SQL forecast the dashboard compares with the bookmakers beats the class
prior without any training, and the trained model beats it. Both are
retrospective: the forecasts were recomputed on 2 December from inputs bounded
by each kick-off, not stored before the matches were played.
