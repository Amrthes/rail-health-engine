"""Generate a noisy synthetic rail-health dataset and train a LightGBM classifier."""

from __future__ import annotations

import pickle
import sys
from pathlib import Path

import numpy as np
from lightgbm import LGBMClassifier
from sklearn.metrics import (
    classification_report,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from models.health_model import FEATURE_NAMES, HEALTHY_MIN, predict_health_rules  # noqa: E402

MODEL_PATH = Path(__file__).resolve().parent / "health_model.pkl"
N_SAMPLES = 12_000
RANDOM_SEED = 42
LABEL_FLIP_RATE = 0.06


def _clip01(value: float) -> float:
    return float(np.clip(value, 0.0, 1.0))


def _sample_true_state(rng: np.random.Generator) -> dict[str, float]:
    """Draw a latent bank state: healthy, degrading, or severe outage."""
    mode = rng.choice(["healthy", "degrading", "severe"], p=[0.42, 0.33, 0.25])
    if mode == "healthy":
        success = float(rng.uniform(0.93, 0.995))
        timeout = float(rng.uniform(0.0, 0.025))
        avg_latency = float(rng.uniform(80.0, 260.0))
        volume = float(rng.integers(20, 180))
    elif mode == "degrading":
        success = float(rng.uniform(0.55, 0.82))
        timeout = float(rng.uniform(0.06, 0.22))
        avg_latency = float(rng.uniform(400.0, 1400.0))
        volume = float(rng.integers(15, 160))
    else:
        success = float(rng.uniform(0.08, 0.45))
        timeout = float(rng.uniform(0.20, 0.55))
        avg_latency = float(rng.uniform(1200.0, 3200.0))
        volume = float(rng.integers(8, 140))

    timeout = min(timeout, 1.0 - success)
    failure = max(0.0, 1.0 - success - timeout)
    p95 = avg_latency * float(rng.uniform(1.08, 1.55))
    return {
        "success_rate_60s": success,
        "failure_rate_60s": failure,
        "timeout_rate_60s": timeout,
        "avg_latency_60s": avg_latency,
        "p95_latency_60s": p95,
        "request_volume_60s": volume,
    }


def _observe(true: dict[str, float], rng: np.random.Generator) -> dict[str, float]:
    """Measurement noise on the 60s rolling-window features."""
    success = _clip01(true["success_rate_60s"] + float(rng.normal(0.0, 0.035)))
    timeout = _clip01(true["timeout_rate_60s"] + float(rng.normal(0.0, 0.025)))
    timeout = min(timeout, 1.0 - success)
    failure = _clip01(1.0 - success - timeout + float(rng.normal(0.0, 0.02)))
    total = success + failure + timeout
    if total > 0:
        success, failure, timeout = success / total, failure / total, timeout / total
    avg_latency = max(0.0, true["avg_latency_60s"] + float(rng.normal(0.0, 90.0)))
    p95 = max(avg_latency, true["p95_latency_60s"] + float(rng.normal(0.0, 120.0)))
    volume = max(0.0, true["request_volume_60s"] + float(rng.normal(0.0, 12.0)))
    return {
        "success_rate_60s": success,
        "failure_rate_60s": failure,
        "timeout_rate_60s": timeout,
        "avg_latency_60s": avg_latency,
        "p95_latency_60s": p95,
        "request_volume_60s": round(volume),
    }


def generate_dataset(
    n_samples: int = N_SAMPLES, seed: int = RANDOM_SEED
) -> tuple[np.ndarray, np.ndarray]:
    """Feature matrix + binary labels (1 = bank was actually degrading).

    Ground truth uses the Step-4 rule score on the latent (clean) state:
    degrading if health_score < HEALTHY_MIN. Observed features are noisy, and a
    small fraction of labels are flipped.
    """
    rng = np.random.default_rng(seed)
    rows: list[list[float]] = []
    labels: list[int] = []
    for _ in range(n_samples):
        true_state = _sample_true_state(rng)
        true_score = predict_health_rules(true_state)
        y = int(true_score < HEALTHY_MIN)
        if rng.random() < LABEL_FLIP_RATE:
            y = 1 - y
        observed = _observe(true_state, rng)
        rows.append([float(observed[name]) for name in FEATURE_NAMES])
        labels.append(y)
    return np.asarray(rows, dtype=np.float64), np.asarray(labels, dtype=np.int32)


def train_and_evaluate(
    X: np.ndarray, y: np.ndarray, seed: int = RANDOM_SEED
) -> tuple[LGBMClassifier, dict[str, float]]:
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=seed, stratify=y
    )
    model = LGBMClassifier(
        n_estimators=250,
        learning_rate=0.05,
        num_leaves=31,
        max_depth=6,
        min_child_samples=20,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=seed,
        verbosity=-1,
    )
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    y_proba = model.predict_proba(X_test)[:, 1]
    metrics = {
        "precision": float(precision_score(y_test, y_pred, zero_division=0)),
        "recall": float(recall_score(y_test, y_pred, zero_division=0)),
        "f1": float(f1_score(y_test, y_pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_test, y_proba)),
        "n_train": float(len(y_train)),
        "n_test": float(len(y_test)),
        "pos_rate": float(y.mean()),
    }
    print()
    print("Held-out test metrics  (1 = degrading / unhealthy rail)")
    print(f"  samples   train={int(metrics['n_train'])}  test={int(metrics['n_test'])}")
    print(f"  prevalence of degrading class: {metrics['pos_rate']:.1%}")
    print(f"  Precision  {metrics['precision']:.4f}")
    print(f"  Recall     {metrics['recall']:.4f}")
    print(f"  F1         {metrics['f1']:.4f}")
    print(f"  ROC-AUC    {metrics['roc_auc']:.4f}")
    print()
    print(classification_report(y_test, y_pred, target_names=["healthy", "degrading"], digits=4))
    return model, metrics


def save_model(model: LGBMClassifier, path: Path = MODEL_PATH) -> None:
    payload = {
        "model": model,
        "feature_names": list(FEATURE_NAMES),
        "positive_class": "degrading",
        "health_score": "1 - P(degrading)",
    }
    with path.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"Saved {path}")


def main() -> None:
    print(
        f"Generating {N_SAMPLES} synthetic samples "
        f"(Step-4 rule labels, feature noise + {LABEL_FLIP_RATE:.0%} label noise)..."
    )
    X, y = generate_dataset()
    model, _metrics = train_and_evaluate(X, y)
    save_model(model)


if __name__ == "__main__":
    main()
