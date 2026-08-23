"""Rail health score (0–1): LightGBM when models/health_model.pkl exists, else rules."""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import Any, Mapping

# Weights sum to 1.0 so the blended score stays in [0, 1].
WEIGHT_SUCCESS = 0.50
WEIGHT_TIMEOUT = 0.30
WEIGHT_LATENCY = 0.20

# Latency at 200ms is fully healthy; 5× baseline (1000ms) scores 0 on this term.
LATENCY_BASELINE_MS = 200.0
LATENCY_ZERO_MS = 5.0 * LATENCY_BASELINE_MS

HEALTHY_MIN = 0.70
DEGRADING_MIN = 0.30

FEATURE_NAMES: tuple[str, ...] = (
    "success_rate_60s",
    "failure_rate_60s",
    "timeout_rate_60s",
    "avg_latency_60s",
    "p95_latency_60s",
    "request_volume_60s",
)

_FEATURE_DEFAULTS: dict[str, float] = {
    "success_rate_60s": 1.0,
    "failure_rate_60s": 0.0,
    "timeout_rate_60s": 0.0,
    "avg_latency_60s": 0.0,
    "p95_latency_60s": 0.0,
    "request_volume_60s": 0.0,
}

_MODEL_PATH = Path(__file__).resolve().parent / "health_model.pkl"
_MODEL_BUNDLE: dict[str, Any] | None = None
_MODEL_LOAD_ATTEMPTED = False


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _latency_score(avg_latency_ms: float) -> float:
    """Map avg latency to [0, 1]: <=0ms or at baseline is 1; LATENCY_ZERO_MS is 0."""
    if avg_latency_ms <= 0.0:
        return 1.0
    return _clamp01(1.0 - avg_latency_ms / LATENCY_ZERO_MS)


def predict_health_rules(features: Mapping[str, float | int]) -> float:
    """Rule-based health_score in [0, 1] from Step-2 telemetry features (1 = healthy)."""
    success = float(features.get("success_rate_60s", 1.0))
    timeout = float(features.get("timeout_rate_60s", 0.0))
    avg_latency = float(features.get("avg_latency_60s", 0.0))

    success_term = _clamp01(success)
    timeout_term = _clamp01(1.0 - timeout)
    latency_term = _latency_score(avg_latency)

    score = (
        WEIGHT_SUCCESS * success_term
        + WEIGHT_TIMEOUT * timeout_term
        + WEIGHT_LATENCY * latency_term
    )
    return round(_clamp01(score), 4)


def _load_model_bundle() -> dict[str, Any] | None:
    global _MODEL_BUNDLE, _MODEL_LOAD_ATTEMPTED
    if _MODEL_LOAD_ATTEMPTED:
        return _MODEL_BUNDLE
    _MODEL_LOAD_ATTEMPTED = True
    if not _MODEL_PATH.is_file():
        return None
    try:
        with _MODEL_PATH.open("rb") as handle:
            payload = pickle.load(handle)
        if not isinstance(payload, dict) or "model" not in payload:
            return None
        _MODEL_BUNDLE = payload
    except Exception:
        _MODEL_BUNDLE = None
    return _MODEL_BUNDLE


def _feature_row(features: Mapping[str, float | int], names: tuple[str, ...] | list[str]) -> list[list[float]]:
    row: list[float] = []
    for name in names:
        raw = features.get(name, _FEATURE_DEFAULTS.get(name, 0.0))
        row.append(float(raw))
    return [row]


def predict_health(features: Mapping[str, float | int]) -> float:
    """Return a health_score in [0, 1] (1 = healthy).

    Uses the trained LightGBM classifier when models/health_model.pkl is present:
    health_score = 1 - P(degrading). Falls back to predict_health_rules otherwise.
    """
    bundle = _load_model_bundle()
    if bundle is None:
        return predict_health_rules(features)

    model = bundle["model"]
    names = bundle.get("feature_names") or FEATURE_NAMES
    try:
        proba = model.predict_proba(_feature_row(features, names))[0]
        # Class 1 is "degrading" (see train_model.py).
        p_degrading = float(proba[1] if len(proba) > 1 else proba[0])
    except Exception:
        return predict_health_rules(features)
    return round(_clamp01(1.0 - p_degrading), 4)


def classify_health(score: float) -> str:
    """Bucket a health_score into Healthy / Degrading / Unhealthy."""
    if score >= HEALTHY_MIN:
        return "Healthy"
    if score >= DEGRADING_MIN:
        return "Degrading"
    return "Unhealthy"
