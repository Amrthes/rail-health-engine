"""In-memory rolling-window payment telemetry (last 60 seconds, per bank)."""

from __future__ import annotations

import math
import threading
from collections import defaultdict, deque
from dataclasses import dataclass
from time import time
from typing import Deque

WINDOW_SECONDS = 60.0

EMPTY_FEATURES: dict[str, float | int] = {
    "success_rate_60s": 1.0,
    "failure_rate_60s": 0.0,
    "timeout_rate_60s": 0.0,
    "avg_latency_60s": 0.0,
    "p95_latency_60s": 0.0,
    "request_volume_60s": 0,
}


@dataclass(frozen=True, slots=True)
class PaymentResult:
    timestamp: float
    status: str
    latency_ms: float


_windows: dict[str, Deque[PaymentResult]] = defaultdict(deque)
_lock = threading.Lock()


def _now() -> float:
    return time()


def _prune(bank_id: str, now: float | None = None) -> Deque[PaymentResult]:
    cutoff = (now if now is not None else _now()) - WINDOW_SECONDS
    window = _windows[bank_id]
    while window and window[0].timestamp < cutoff:
        window.popleft()
    return window


def _p95(sorted_latencies: list[float]) -> float:
    n = len(sorted_latencies)
    if n == 0:
        return 0.0
    # Nearest-rank percentile: the smallest value at or above rank ceil(p * n).
    rank = max(1, math.ceil(0.95 * n))
    return sorted_latencies[rank - 1]


def clear(bank_id: str | None = None) -> None:
    """Drop rolling-window samples for one bank, or for every bank if omitted."""
    with _lock:
        if bank_id is None:
            _windows.clear()
        else:
            _windows.pop(bank_id, None)


def log_result(bank_id: str, status: str, latency_ms: float) -> None:
    """Append a payment outcome and drop samples older than 60 seconds."""
    now = _now()
    with _lock:
        window = _prune(bank_id, now)
        window.append(PaymentResult(timestamp=now, status=status, latency_ms=float(latency_ms)))


def get_features(bank_id: str) -> dict[str, float | int]:
    """Compute last-60s rates, latency stats, and volume for a bank."""
    with _lock:
        records = list(_prune(bank_id))
    n = len(records)
    if n == 0:
        return dict(EMPTY_FEATURES)

    successes = 0
    failures = 0
    timeouts = 0
    latencies: list[float] = []
    for record in records:
        latencies.append(record.latency_ms)
        if record.status == "success":
            successes += 1
        elif record.status == "failure":
            failures += 1
        elif record.status == "timeout":
            timeouts += 1

    latencies.sort()
    return {
        "success_rate_60s": successes / n,
        "failure_rate_60s": failures / n,
        "timeout_rate_60s": timeouts / n,
        "avg_latency_60s": sum(latencies) / n,
        "p95_latency_60s": _p95(latencies),
        "request_volume_60s": n,
    }
