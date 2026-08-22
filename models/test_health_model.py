"""Sanity-check health scores against healthy vs degraded features."""

from __future__ import annotations

from models.health_model import classify_health, predict_health, predict_health_rules

HEALTHY_FEATURES: dict[str, float | int] = {
    "success_rate_60s": 0.98,
    "failure_rate_60s": 0.01,
    "timeout_rate_60s": 0.01,
    "avg_latency_60s": 150.0,
    "p95_latency_60s": 180.0,
    "request_volume_60s": 50,
}

DEGRADED_FEATURES: dict[str, float | int] = {
    "success_rate_60s": 0.60,
    "failure_rate_60s": 0.20,
    "timeout_rate_60s": 0.20,
    "avg_latency_60s": 1500.0,
    "p95_latency_60s": 1800.0,
    "request_volume_60s": 50,
}


def _report(name: str, score: float) -> None:
    label = classify_health(score)
    print(f"{name}: score={score:.4f}  label={label}")


def main() -> None:
    rule_healthy = predict_health_rules(HEALTHY_FEATURES)
    rule_degraded = predict_health_rules(DEGRADED_FEATURES)
    _report("Rule-based healthy (Bank A baseline)", rule_healthy)
    _report("Rule-based degraded (/admin/degrade/B defaults)", rule_degraded)

    assert classify_health(rule_healthy) == "Healthy"
    assert classify_health(rule_degraded) == "Degrading"
    assert rule_healthy > rule_degraded

    live_healthy = predict_health(HEALTHY_FEATURES)
    live_degraded = predict_health(DEGRADED_FEATURES)
    _report("predict_health() healthy", live_healthy)
    _report("predict_health() degraded", live_degraded)
    assert live_healthy > live_degraded
    assert classify_health(live_healthy) == "Healthy"
    assert classify_health(live_degraded) != "Healthy"

    print("\nThresholds look right: healthy stays Healthy, degraded is not Healthy.")


if __name__ == "__main__":
    main()
