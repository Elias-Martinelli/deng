"""Score the baseline on one and on two past seasons (backlog 1.11, issue #112).

Trains the fixed baseline of `deng.model_baseline` on one and on two past
seasons and scores both on the same later season, so the only difference is
the amount of labelled history. A paired bootstrap over the test matches says
whether the difference in log loss is larger than chance.

    .venv/bin/python scripts/season_learning_curve.py \
        --dataset data/processed/<export>/matches.csv.gz \
        --output docs/evidence/season-learning-curve-<date>.json

Reads the export of `make dataset`; writes one small JSON, no model files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier

from deng.model_baseline import CLASSES, FEATURES, TARGET, build_model, chronological_split, metrics

# (name, train_from, train_before, test_before). Seasons run July to June.
RUNS = [
    ("test 2025/26, train 2024/25", "2024-07-01", "2025-07-01", "2026-07-01"),
    ("test 2025/26, train 2023/24-2024/25", None, "2025-07-01", "2026-07-01"),
    ("test 2024/25, train 2023/24", None, "2024-07-01", "2025-07-01"),
]
BOOTSTRAP_SAMPLES = 2000


def per_match_log_loss(labels: pd.Series, probabilities: np.ndarray) -> np.ndarray:
    """The log loss of every single test match, so two models can be paired."""
    index = np.array([CLASSES.index(label) for label in labels])
    chosen = probabilities[np.arange(len(index)), index]
    return -np.log(np.clip(chosen, 1e-15, 1.0))


def fit(frame: pd.DataFrame, train_from, train_before, test_before):
    """Fit the baseline and the class prior on one window, score its test season."""
    train, test = chronological_split(frame, train_before, test_before, train_from=train_from)
    model = build_model().fit(train[FEATURES], train[TARGET])
    prior = DummyClassifier(strategy="prior").fit(train[FEATURES], train[TARGET])
    probabilities = model.predict_proba(test[FEATURES])
    full_history = (train.home_matches_last_10 == 10) & (train.away_matches_last_10 == 10)
    return (
        test,
        probabilities,
        {
            "train_from": train_from,
            "train_before": train_before,
            "test_before": test_before,
            "train_rows": len(train),
            "test_rows": len(test),
            "train_rows_with_ten_prior_matches_both_sides": int(full_history.sum()),
            "logistic": metrics(test[TARGET], probabilities),
            "training_class_prior": metrics(test[TARGET], prior.predict_proba(test[FEATURES])),
        },
    )


def paired_bootstrap(fewer: np.ndarray, more: np.ndarray) -> dict:
    """Mean log-loss gain of `more` over `fewer` with a 95% interval."""
    gain = fewer - more
    rng = np.random.default_rng(0)
    samples = rng.choice(gain, size=(BOOTSTRAP_SAMPLES, len(gain)), replace=True).mean(axis=1)
    low, high = np.percentile(samples, [2.5, 97.5])
    return {
        "mean_log_loss_gain": float(gain.mean()),
        "ci95": [float(low), float(high)],
        "share_of_resamples_with_gain": float((samples > 0).mean()),
        "resamples": BOOTSTRAP_SAMPLES,
    }


def main() -> None:
    """Run every window, write the report and print one line per window."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    frame = pd.read_csv(args.dataset, low_memory=False)
    report: dict = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
        "dataset_rows": len(frame),
        "competitions": sorted(frame.competition_code.dropna().unique().tolist()),
        "runs": {},
    }
    losses = {}
    for name, train_from, train_before, test_before in RUNS:
        test, probabilities, result = fit(frame, train_from, train_before, test_before)
        report["runs"][name] = result
        losses[name] = (test.match_id.to_numpy(), per_match_log_loss(test[TARGET], probabilities))

    one, two = (losses[RUNS[0][0]], losses[RUNS[1][0]])
    assert (one[0] == two[0]).all(), "both windows must be scored on the same matches"
    report["second_season_vs_one"] = paired_bootstrap(one[1], two[1])

    args.output.write_text(json.dumps(report, indent=2) + "\n")
    for name, result in report["runs"].items():
        model, prior = result["logistic"], result["training_class_prior"]
        print(
            f"{name:<38} train {result['train_rows']:>5}  test {result['test_rows']:>5}  "
            f"log loss {model['log_loss']:.4f} (prior {prior['log_loss']:.4f})  "
            f"accuracy {model['accuracy']:.4f}"
        )
    gain = report["second_season_vs_one"]
    print(
        f"second season: log-loss gain {gain['mean_log_loss_gain']:+.4f}, "
        f"95% CI [{gain['ci95'][0]:+.4f}, {gain['ci95'][1]:+.4f}]"
    )


if __name__ == "__main__":
    main()
