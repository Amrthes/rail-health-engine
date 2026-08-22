"""Send round-robin payment traffic to the bank simulator and log telemetry."""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

# Allow `python traffic_generator.py` from orchestrator/ or project root.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from orchestrator.telemetry import get_features, log_result  # noqa: E402

BANKS = ("A", "B", "C")
DEFAULT_URL = "http://127.0.0.1:8001"
STATUS_EVERY_S = 5.0
REQUEST_TIMEOUT_S = 10.0


def _send_one(bank_id: str, base_url: str) -> None:
    started = time.monotonic()
    try:
        response = requests.post(f"{base_url}/pay/{bank_id}", timeout=REQUEST_TIMEOUT_S)
        response.raise_for_status()
        payload = response.json()
        log_result(
            str(payload.get("bank_id", bank_id)),
            str(payload["status"]),
            float(payload["latency_ms"]),
        )
    except (requests.RequestException, KeyError, TypeError, ValueError):
        elapsed_ms = (time.monotonic() - started) * 1000.0
        log_result(bank_id, "timeout", elapsed_ms)


def _format_bank(bank_id: str) -> str:
    feats = get_features(bank_id)
    return (
        f"{bank_id} suc={feats['success_rate_60s']:.2f} "
        f"lat={feats['avg_latency_60s']:.0f}ms "
        f"to={feats['timeout_rate_60s']:.2f} "
        f"n={feats['request_volume_60s']}"
    )


def _print_status(elapsed_s: float) -> None:
    line = " | ".join(_format_bank(bank_id) for bank_id in BANKS)
    print(f"t={elapsed_s:6.1f}s  {line}", flush=True)


def run(rate: float, duration: float, base_url: str) -> None:
    interval = 1.0 / rate
    start = time.monotonic()
    end = start + duration
    next_send = start
    next_status = start + STATUS_EVERY_S
    bank_index = 0
    workers = max(8, int(rate * 4))

    print(
        f"Sending {rate:g} req/s round-robin to {base_url} for {duration:g}s "
        f"(banks {', '.join(BANKS)})",
        flush=True,
    )
    _print_status(0.0)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        while True:
            now = time.monotonic()
            if now >= end:
                break
            if now >= next_status:
                _print_status(now - start)
                next_status += STATUS_EVERY_S
            if now >= next_send:
                bank_id = BANKS[bank_index % len(BANKS)]
                bank_index += 1
                executor.submit(_send_one, bank_id, base_url)
                next_send += interval
                if next_send < now:
                    next_send = now
                continue
            sleep_until = min(end, next_send, next_status)
            time.sleep(max(0.0, sleep_until - now))

    _print_status(time.monotonic() - start)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate simulated payment traffic.")
    parser.add_argument("--rate", type=float, default=5.0, help="Requests per second (default: 5)")
    parser.add_argument(
        "--duration",
        type=float,
        default=120.0,
        help="How long to run, in seconds (default: 120)",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help=f"Bank simulator base URL (default: {DEFAULT_URL})",
    )
    args = parser.parse_args()
    if args.rate <= 0:
        parser.error("--rate must be > 0")
    if args.duration <= 0:
        parser.error("--duration must be > 0")
    run(rate=args.rate, duration=args.duration, base_url=args.url.rstrip("/"))


if __name__ == "__main__":
    main()
