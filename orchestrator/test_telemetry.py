"""Log 50 fake Bank B results and print rolling-window features."""

from __future__ import annotations

import math
from pprint import pprint

from orchestrator.telemetry import get_features, log_result

BANK_ID = "B"
N = 50


def fake_status(i: int) -> str:
    # 30 success / 10 failure / 10 timeout
    remainder = i % 5
    if remainder == 0:
        return "timeout"
    if remainder == 1:
        return "failure"
    return "success"


def fake_latency_ms(i: int) -> float:
    return 80.0 + i * 12.0


def expected_features(statuses: list[str], latencies: list[float]) -> dict[str, float | int]:
    n = len(statuses)
    sorted_lat = sorted(latencies)
    rank = max(1, math.ceil(0.95 * n))
    return {
        "success_rate_60s": statuses.count("success") / n,
        "failure_rate_60s": statuses.count("failure") / n,
        "timeout_rate_60s": statuses.count("timeout") / n,
        "avg_latency_60s": sum(latencies) / n,
        "p95_latency_60s": sorted_lat[rank - 1],
        "request_volume_60s": n,
    }


def main() -> None:
    print("Empty window (Bank B):")
    pprint(get_features(BANK_ID))

    statuses = [fake_status(i) for i in range(N)]
    latencies = [fake_latency_ms(i) for i in range(N)]
    for status, latency in zip(statuses, latencies):
        log_result(BANK_ID, status, latency)

    computed = get_features(BANK_ID)
    expected = expected_features(statuses, latencies)

    print(f"\nAfter {N} results for Bank B:")
    print("counts:", {s: statuses.count(s) for s in ("success", "failure", "timeout")})
    print("computed:")
    pprint(computed)
    print("expected:")
    pprint(expected)
    print("match:", computed == expected)


if __name__ == "__main__":
    main()
