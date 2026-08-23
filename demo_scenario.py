"""Live judge demo: predictive rail routing vs blind round-robin under an outage."""

from __future__ import annotations

import os
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from threading import Lock

import requests

ORCH_URL = "http://127.0.0.1:8000"
SIM_URL = "http://127.0.0.1:8001"
BANKS = ("A", "B", "C")

RATE = 5.0
HEALTHY_S = 20.0
MILD_S = 10.0
SEVERE_S = 30.0
SNAPSHOT_S = 5.0
AGENT_POLL_S = 1.0
REQUEST_TIMEOUT_S = 15.0
CANARY_EVERY_S = 2.0
CANARY_BURST = 8

# Staged Bank B outage: mild (Degrading) then worse (Unhealthy).
MILD_B = {"success_rate": 0.70, "latency_ms": 700.0, "timeout_rate": 0.10}
SEVERE_B = {"success_rate": 0.20, "latency_ms": 2200.0, "timeout_rate": 0.45}

HTTP = requests.Session()
HTTP.headers["Accept"] = "application/json"


def _enable_windows_ansi() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        os.system("")


_enable_windows_ansi()

BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[91m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
WHITE = "\033[97m"
RESET = "\033[0m"


def c(color: str, text: str) -> str:
    return f"{color}{text}{RESET}"


def label_color(label: str) -> str:
    if label == "Healthy":
        return GREEN
    if label == "Degrading":
        return YELLOW
    return RED


def bar(count: int, total: int, width: int = 16) -> str:
    if total <= 0:
        filled = 0
    else:
        filled = round(width * count / total)
        filled = min(width, max(0, filled))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def pct(part: int, total: int) -> str:
    if total <= 0:
        return "  n/a"
    return f"{100.0 * part / total:5.1f}%"


def fmt_t(elapsed_s: float) -> str:
    return f"t={elapsed_s:5.1f}s"


@dataclass
class PaymentRecord:
    elapsed_s: float
    phase: str
    bank_id: str
    status: str
    score: float
    label: str
    reason: str


@dataclass
class DemoState:
    lock: Lock = field(default_factory=Lock)
    records: list[PaymentRecord] = field(default_factory=list)
    phase: str = "healthy"
    seen_explanations: int = 0
    last_chosen: str = "?"
    last_reason: str = ""


STATE = DemoState()


def die(message: str, exc: Exception | None = None) -> None:
    print()
    print(c(RED, "  Demo cannot start: ") + message)
    if exc:
        print(c(DIM, f"  {type(exc).__name__}: {exc}"))
    print(c(DIM, "  Need both services running:"))
    print(c(DIM, "    python -m bank_simulator.main          # port 8001"))
    print(c(DIM, "    uvicorn orchestrator.main:app --port 8000"))
    sys.exit(1)


def orch_get(path: str, timeout: float = 5.0):
    return HTTP.get(f"{ORCH_URL}{path}", timeout=timeout)


def orch_post(path: str, json: dict | None = None, timeout: float = REQUEST_TIMEOUT_S):
    return HTTP.post(f"{ORCH_URL}{path}", json=json, timeout=timeout)


def sim_post(path: str, json: dict | None = None, timeout: float = REQUEST_TIMEOUT_S):
    return HTTP.post(f"{SIM_URL}{path}", json=json, timeout=timeout)


def check_services() -> None:
    try:
        r = HTTP.get(f"{SIM_URL}/admin/status", timeout=3.0)
        r.raise_for_status()
    except Exception as exc:
        die("bank simulator is not reachable at 127.0.0.1:8001", exc)
    try:
        r = HTTP.get(f"{ORCH_URL}/health", timeout=3.0)
        r.raise_for_status()
    except Exception as exc:
        die("orchestrator is not reachable at 127.0.0.1:8000", exc)


def reset_all_banks() -> list[dict]:
    response = sim_post("/admin/reset", timeout=5.0)
    response.raise_for_status()
    return response.json()


def reset_orchestrator() -> None:
    response = orch_post("/admin/reset", timeout=5.0)
    response.raise_for_status()


def degrade_b(body: dict) -> dict:
    response = sim_post("/admin/degrade/B", json=body, timeout=5.0)
    response.raise_for_status()
    return response.json()


def clear_bank_telemetry(bank_id: str) -> None:
    response = orch_post(f"/admin/clear-telemetry/{bank_id}", timeout=5.0)
    response.raise_for_status()


def fetch_scores() -> list[dict]:
    response = orch_get("/health-scores", timeout=5.0)
    response.raise_for_status()
    return response.json()


def fetch_agent_log() -> list[str]:
    response = orch_get("/agent-log", timeout=5.0)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        return []
    return [str(item) for item in payload]


def probe_bank(bank_id: str) -> None:
    orch_post(f"/pay/{bank_id}", timeout=REQUEST_TIMEOUT_S)


def probe_burst(bank_id: str, n: int, workers: int) -> None:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(probe_bank, bank_id) for _ in range(n)]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception:
                pass


def warmup_probes(workers: int) -> None:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(probe_bank, bank_id) for bank_id in BANKS for _ in range(4)]
        for future in as_completed(futures):
            try:
                future.result()
            except Exception:
                pass


def route_one(elapsed_s: float) -> None:
    try:
        response = orch_post("/route-payment", timeout=REQUEST_TIMEOUT_S)
        response.raise_for_status()
        payload = response.json()
    except Exception:
        with STATE.lock:
            STATE.records.append(
                PaymentRecord(
                    elapsed_s=elapsed_s,
                    phase=STATE.phase,
                    bank_id="?",
                    status="timeout",
                    score=0.0,
                    label="?",
                    reason="orchestrator request failed",
                )
            )
        return

    payment = payload.get("payment") or {}
    with STATE.lock:
        STATE.last_chosen = str(payload.get("chosen_bank", "?"))
        STATE.last_reason = str(payload.get("reason", ""))
        STATE.records.append(
            PaymentRecord(
                elapsed_s=elapsed_s,
                phase=STATE.phase,
                bank_id=STATE.last_chosen,
                status=str(payment.get("status", "failure")),
                score=float(payload.get("score") or 0.0),
                label=str(payload.get("label", "")),
                reason=STATE.last_reason,
            )
        )


def print_banner() -> None:
    line = "=" * 72
    print()
    print(c(CYAN, line))
    print(c(BOLD, "  RAIL HEALTH ENGINE") + c(DIM, "  ·  live routing demo"))
    print(c(CYAN, line))
    print()
    print(f"  Predictive router  {ORCH_URL}")
    print(f"  Bank simulator     {SIM_URL}")
    print(f"  Traffic            {RATE:g} req/s for {HEALTHY_S + MILD_S + SEVERE_S:.0f}s")
    print()


def print_rates(title: str, banks: list[dict]) -> None:
    print(c(BOLD, f"  {title}"))
    for item in banks:
        print(
            f"    Bank {item['bank_id']}  success={item['success_rate']:.0%}  "
            f"latency={item['latency_ms']:.0f}ms  timeout={item['timeout_rate']:.1%}"
        )
    print()


def format_scores(scores: list[dict]) -> str:
    parts: list[str] = []
    by_id = {str(item.get("bank_id")): item for item in scores}
    for bank_id in BANKS:
        item = by_id.get(bank_id) or {}
        score = float(item.get("score") or 0.0)
        label = str(item.get("label") or "?")
        parts.append(
            f"{bank_id} {score:.2f} " + c(label_color(label), f"{label:<10}")
        )
    return "  ".join(parts)


def mix_counts(records: list[PaymentRecord]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for rec in records:
        counts[rec.bank_id] += 1
    return counts


def print_mix(records: list[PaymentRecord], indent: str = "           ") -> None:
    counts = mix_counts(records)
    total = len(records)
    print(f"{indent}traffic  ", end="")
    chunks: list[str] = []
    for bank_id in BANKS:
        n = counts.get(bank_id, 0)
        color = RED if bank_id == "B" else WHITE
        chunks.append(
            f"{bank_id} {bar(n, total)} {n:3d} {c(color if bank_id == 'B' else DIM, pct(n, total))}"
        )
    print("   ".join(chunks))


def print_new_explanations() -> None:
    try:
        log = fetch_agent_log()
    except Exception:
        return
    with STATE.lock:
        already = STATE.seen_explanations
        STATE.seen_explanations = len(log)
    new_items = log[already:]
    for text in new_items:
        wrapped = " ".join(text.split())
        print()
        print(c(YELLOW, "           AGENT  ") + wrapped)
        print()


def print_snapshot(elapsed_s: float, phase_title: str) -> None:
    try:
        scores = fetch_scores()
    except Exception as exc:
        print(f"  {fmt_t(elapsed_s)}  {c(RED, 'health-scores unavailable')} ({exc})")
        return

    with STATE.lock:
        all_recs = list(STATE.records)
        phase_recs = [rec for rec in all_recs if rec.phase == STATE.phase]
        chosen = STATE.last_chosen
        reason = STATE.last_reason

    window = phase_recs[-max(1, int(RATE * SNAPSHOT_S)) :] if phase_recs else []
    print(f"  {c(DIM, fmt_t(elapsed_s))}  {c(BOLD, phase_title)}")
    print(f"           health   {format_scores(scores)}")
    if window:
        print_mix(window)
    if chosen != "?":
        print(f"           last     → Bank {c(BOLD, chosen)}  {c(DIM, reason)}")
    print_new_explanations()


def print_event(elapsed_s: float, message: str) -> None:
    print()
    print(c(CYAN, f"  {fmt_t(elapsed_s)}  ▸ {message}"))
    print()


def success_rate(records: list[PaymentRecord]) -> float:
    if not records:
        return 0.0
    ok = sum(1 for rec in records if rec.status == "success")
    return ok / len(records)


def replay_round_robin(n: int, workers: int) -> list[str]:
    """Fire n payments round-robin at the simulator (current bank rates)."""
    if n <= 0:
        return []
    statuses: list[str] = []

    def _one(bank_id: str) -> str:
        try:
            response = sim_post(f"/pay/{bank_id}", timeout=REQUEST_TIMEOUT_S)
            response.raise_for_status()
            return str(response.json().get("status", "failure"))
        except Exception:
            return "timeout"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_one, BANKS[i % 3]) for i in range(n)]
        for future in as_completed(futures):
            statuses.append(future.result())
    return statuses


def print_summary(rr_all: list[str], rr_outage: list[str]) -> None:
    with STATE.lock:
        live = list(STATE.records)
    outage = [rec for rec in live if rec.phase != "healthy"]
    live_ok = sum(1 for rec in live if rec.status == "success")
    outage_ok = sum(1 for rec in outage if rec.status == "success")
    rr_ok = sum(1 for status in rr_all if status == "success")
    rr_outage_ok = sum(1 for status in rr_outage if status == "success")

    live_rate = success_rate(live)
    outage_rate = success_rate(outage)
    rr_rate = (rr_ok / len(rr_all)) if rr_all else 0.0
    rr_outage_rate = (rr_outage_ok / len(rr_outage)) if rr_outage else 0.0
    lift = (outage_rate - rr_outage_rate) * 100.0

    line = "=" * 72
    print()
    print(c(CYAN, line))
    print(c(BOLD, "  SUMMARY"))
    print(c(CYAN, line))
    print()
    print(c(BOLD, "  Predictive routing  (live, health-aware)"))
    print(f"    {len(live):3d} payments   {live_ok:3d} succeeded   {c(GREEN, f'{live_rate:6.1%}')}")
    if outage:
        b_share = mix_counts(outage).get("B", 0)
        print(
            f"    during outage: {len(outage)} payments, "
            f"{c(GREEN, f'{outage_rate:.1%}')} success, "
            f"Bank B share {c(RED, pct(b_share, len(outage)).strip())}"
        )
        print_mix(outage, indent="    ")
    print()
    print(c(BOLD, "  Blind round-robin  (replay, same bank rates, ignore health)"))
    print(f"    {len(rr_all):3d} payments   {rr_ok:3d} succeeded   {c(YELLOW, f'{rr_rate:6.1%}')}")
    if rr_outage:
        print(
            f"    during outage: {len(rr_outage)} payments, "
            f"{c(YELLOW, f'{rr_outage_rate:.1%}')} success, "
            f"Bank B share 33%"
        )
    print()
    if outage and rr_outage:
        sign = "+" if lift >= 0 else ""
        lift_color = GREEN if lift >= 0 else RED
        print(
            c(BOLD, "  Lift during outage  ")
            + c(lift_color, f"{sign}{lift:.1f} percentage points")
        )
        print(
            c(DIM, "  Predictive routing stopped sending customer traffic into failing Bank B;")
        )
        print(c(DIM, "  round-robin kept a third of payments on B the whole time."))
    print()
    print(c(CYAN, line))
    print()


def apply_outage_stage(elapsed_s: float, title: str, body: dict, workers: int) -> None:
    degrade_b(body)
    clear_bank_telemetry("B")
    probe_burst("B", CANARY_BURST, workers=min(workers, CANARY_BURST))
    time.sleep(0.4)
    rates = body
    print_event(
        elapsed_s,
        f"{title}  POST /admin/degrade/B  "
        f"success={rates['success_rate']:.0%}  "
        f"latency={rates['latency_ms']:.0f}ms  "
        f"timeout={rates['timeout_rate']:.0%}",
    )


def run() -> None:
    total_s = HEALTHY_S + MILD_S + SEVERE_S
    interval = 1.0 / RATE
    workers = max(12, int(RATE * 6))

    print_banner()
    check_services()

    banks = reset_all_banks()
    reset_orchestrator()
    print_rates("Reset  POST /admin/reset  — all banks healthy", banks)

    print(c(DIM, "  Warming health windows with a few probes per bank..."))
    warmup_probes(workers)
    time.sleep(2.2)
    print()

    start = time.monotonic()
    end = start + total_s
    next_send = start
    next_snap = start
    next_agent = start + AGENT_POLL_S
    next_canary = start + CANARY_EVERY_S
    mild_at = start + HEALTHY_S
    severe_at = start + HEALTHY_S + MILD_S
    mild_done = False
    severe_done = False

    print(c(BOLD, "  PHASE 1") + c(DIM, f"  — steady state  ({HEALTHY_S:.0f}s @ {RATE:g} req/s)"))
    print()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending: set = set()

        def _reap() -> None:
            done = {fut for fut in pending if fut.done()}
            pending.difference_update(done)
            for fut in done:
                try:
                    fut.result()
                except Exception:
                    pass

        while True:
            now = time.monotonic()
            elapsed = now - start

            if not mild_done and now >= mild_at:
                _reap()
                with STATE.lock:
                    STATE.phase = "mild"
                apply_outage_stage(elapsed, "Bank B starts to fail (mild)", MILD_B, workers)
                mild_done = True
                print(c(BOLD, "  PHASE 2") + c(DIM, f"  — mild degradation  ({MILD_S:.0f}s)"))
                print()
                next_snap = now
                continue

            if not severe_done and now >= severe_at:
                _reap()
                with STATE.lock:
                    STATE.phase = "severe"
                apply_outage_stage(elapsed, "Bank B outage deepens", SEVERE_B, workers)
                severe_done = True
                print(c(BOLD, "  PHASE 3") + c(DIM, f"  — severe outage  ({SEVERE_S:.0f}s)"))
                print()
                next_snap = now
                continue

            if now >= end:
                break

            if now >= next_snap:
                title = {
                    "healthy": "steady state",
                    "mild": "mild outage",
                    "severe": "severe outage",
                }.get(STATE.phase, STATE.phase)
                print_snapshot(elapsed, title)
                next_snap += SNAPSHOT_S
                next_agent = now + AGENT_POLL_S
            elif now >= next_agent:
                print_new_explanations()
                next_agent += AGENT_POLL_S

            if now >= next_canary:
                target = "B" if STATE.phase != "healthy" else BANKS[int(elapsed) % 3]
                pending.add(pool.submit(probe_bank, target))
                next_canary += CANARY_EVERY_S

            if now >= next_send:
                pending.add(pool.submit(route_one, elapsed))
                next_send += interval
                if next_send < now:
                    next_send = now
                _reap()
                continue

            sleep_until = min(
                end, next_send, next_snap, next_agent, next_canary, mild_at if not mild_done else end
            )
            if not severe_done:
                sleep_until = min(sleep_until, severe_at)
            time.sleep(max(0.0, sleep_until - time.monotonic()))
            _reap()

        _reap()
        deadline = time.monotonic() + 8.0
        while pending and time.monotonic() < deadline:
            time.sleep(0.05)
            _reap()

    print_snapshot(time.monotonic() - start, "final")

    print()
    print(c(DIM, "  Replaying the same request counts against blind round-robin..."))
    with STATE.lock:
        n_healthy = sum(1 for rec in STATE.records if rec.phase == "healthy")
        n_mild = sum(1 for rec in STATE.records if rec.phase == "mild")
        n_severe = sum(1 for rec in STATE.records if rec.phase == "severe")

    rr_workers = max(20, int(RATE * 8))
    reset_all_banks()
    rr_healthy = replay_round_robin(n_healthy, rr_workers)
    degrade_b(MILD_B)
    rr_mild = replay_round_robin(n_mild, rr_workers)
    degrade_b(SEVERE_B)
    rr_severe = replay_round_robin(n_severe, rr_workers)

    print_summary(rr_healthy + rr_mild + rr_severe, rr_mild + rr_severe)


def main() -> None:
    try:
        run()
    except KeyboardInterrupt:
        print()
        print(c(YELLOW, "  Demo interrupted."))
        sys.exit(130)


if __name__ == "__main__":
    main()
