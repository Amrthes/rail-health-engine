"""Orchestrator API: live health scores and payment routing (in-memory)."""

from __future__ import annotations

import asyncio
import sys
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import requests
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from models.health_model import classify_health, predict_health  # noqa: E402
from orchestrator.agent import explain_routing_decision  # noqa: E402
from orchestrator.telemetry import clear as clear_telemetry, get_features, log_result  # noqa: E402

BANKS = ("A", "B", "C")
BANK_SIMULATOR_URL = "http://127.0.0.1:8001"
SCORE_INTERVAL_S = 2.0
ROUTING_LOG_MAX = 100
PAY_TIMEOUT_S = 10.0
UNHEALTHY = "Unhealthy"

Outcome = Literal["success", "failure", "timeout"]


class BankHealthScore(BaseModel):
    bank_id: str
    score: float = Field(ge=0.0, le=1.0)
    label: str
    scored_at: datetime


class PaymentResult(BaseModel):
    bank_id: str
    status: Outcome
    latency_ms: float
    timestamp: datetime


class RoutePaymentResponse(BaseModel):
    chosen_bank: str
    reason: str
    score: float
    label: str
    health_scores: list[BankHealthScore]
    payment: PaymentResult


class RoutingLogEntry(BaseModel):
    timestamp: datetime
    chosen_bank: str
    health_scores: list[BankHealthScore]
    outcome: Outcome
    explanation: str | None = None


_HEALTH_SCORES: dict[str, BankHealthScore] = {}
_BANK_FEATURES: dict[str, dict[str, float | int]] = {}
_PREVIOUS_LABELS: dict[str, str] = {}
_ROUTING_LOG: deque[RoutingLogEntry] = deque(maxlen=ROUTING_LOG_MAX)
_AGENT_LOG: deque[str] = deque(maxlen=ROUTING_LOG_MAX)
_PENDING_EXPLANATION: str | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _score_payloads(scores: list[BankHealthScore]) -> list[dict]:
    payloads: list[dict] = []
    for item in scores:
        features = dict(_BANK_FEATURES.get(item.bank_id, {}))
        previous_label = _PREVIOUS_LABELS.get(item.bank_id)
        payloads.append(
            {
                "bank_id": item.bank_id,
                "score": item.score,
                "label": item.label,
                "features": features,
                "previous_label": previous_label,
            }
        )
    return payloads


def _labels_changed(new_labels: dict[str, str]) -> bool:
    if not _PREVIOUS_LABELS:
        return False
    return any(_PREVIOUS_LABELS.get(bank_id) != new_labels.get(bank_id) for bank_id in BANKS)


def _refresh_scores() -> tuple[list[BankHealthScore], bool]:
    scored_at = _now()
    updated: dict[str, BankHealthScore] = {}
    features_by_bank: dict[str, dict[str, float | int]] = {}
    for bank_id in BANKS:
        features = get_features(bank_id)
        features_by_bank[bank_id] = features
        score = predict_health(features)
        updated[bank_id] = BankHealthScore(
            bank_id=bank_id,
            score=score,
            label=classify_health(score),
            scored_at=scored_at,
        )
    new_labels = {bank_id: updated[bank_id].label for bank_id in BANKS}
    changed = _labels_changed(new_labels)
    _BANK_FEATURES.clear()
    _BANK_FEATURES.update(features_by_bank)
    _HEALTH_SCORES.clear()
    _HEALTH_SCORES.update(updated)
    return [updated[bank_id] for bank_id in BANKS], changed


def _commit_labels(scores: list[BankHealthScore]) -> None:
    _PREVIOUS_LABELS.clear()
    _PREVIOUS_LABELS.update({item.bank_id: item.label for item in scores})


def _current_scores() -> list[BankHealthScore]:
    if len(_HEALTH_SCORES) < len(BANKS):
        scores, _changed = _refresh_scores()
        if not _PREVIOUS_LABELS:
            _commit_labels(scores)
        return scores
    return [_HEALTH_SCORES[bank_id] for bank_id in BANKS]


def _record_explanation(text: str) -> None:
    global _PENDING_EXPLANATION
    _PENDING_EXPLANATION = text
    _AGENT_LOG.append(text)


def _take_pending_explanation() -> str | None:
    global _PENDING_EXPLANATION
    text = _PENDING_EXPLANATION
    _PENDING_EXPLANATION = None
    return text


async def _explain_if_labels_changed(scores: list[BankHealthScore], changed: bool) -> None:
    if not changed:
        if not _PREVIOUS_LABELS:
            _commit_labels(scores)
        return
    chosen, reason = _select_bank(scores)
    decision = {
        "chosen_bank": chosen.bank_id,
        "reason": reason,
        "score": chosen.score,
        "label": chosen.label,
    }
    try:
        explanation = await asyncio.to_thread(
            explain_routing_decision,
            _score_payloads(scores),
            decision,
        )
    except Exception as exc:
        explanation = (
            f"{reason} Health labels changed: "
            + ", ".join(
                f"{bank_id} {_PREVIOUS_LABELS.get(bank_id, '?')}->{item.label}"
                for bank_id, item in zip(BANKS, scores)
                if _PREVIOUS_LABELS.get(bank_id) != item.label
            )
            + f" ({exc})"
        )
    _record_explanation(explanation)
    _commit_labels(scores)


def _select_bank(scores: list[BankHealthScore]) -> tuple[BankHealthScore, str]:
    eligible = [item for item in scores if item.label != UNHEALTHY]
    used_fallback = not eligible
    pool = eligible or scores
    chosen = max(pool, key=lambda item: (item.score, -BANKS.index(item.bank_id)))
    if used_fallback:
        reason = (
            f"all banks Unhealthy; chose {chosen.bank_id} "
            f"with highest score {chosen.score:.4f}"
        )
    else:
        reason = (
            f"highest health score among eligible banks: "
            f"{chosen.bank_id} {chosen.score:.4f} ({chosen.label})"
        )
    return chosen, reason


def _pay_bank(bank_id: str) -> PaymentResult:
    started_at = time.monotonic()
    try:
        response = requests.post(
            f"{BANK_SIMULATOR_URL}/pay/{bank_id}",
            timeout=PAY_TIMEOUT_S,
        )
        response.raise_for_status()
        payload = response.json()
        timestamp = payload.get("timestamp")
        if isinstance(timestamp, str):
            parsed_ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        else:
            parsed_ts = _now()
        return PaymentResult(
            bank_id=str(payload.get("bank_id", bank_id)),
            status=payload["status"],
            latency_ms=float(payload["latency_ms"]),
            timestamp=parsed_ts,
        )
    except (requests.RequestException, KeyError, TypeError, ValueError):
        elapsed_ms = (time.monotonic() - started_at) * 1000.0
        return PaymentResult(
            bank_id=bank_id,
            status="timeout",
            latency_ms=round(elapsed_ms, 2),
            timestamp=_now(),
        )


async def _score_loop() -> None:
    while True:
        scores, changed = _refresh_scores()
        await _explain_if_labels_changed(scores, changed)
        await asyncio.sleep(SCORE_INTERVAL_S)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_score_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Rail Health Orchestrator",
    description="Scores payment rails from live telemetry and routes to the healthiest bank.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/admin/reset")
def admin_reset() -> dict[str, str]:
    """Clear scores, routing/agent logs, and telemetry (live-demo helper)."""
    global _PENDING_EXPLANATION
    clear_telemetry()
    _HEALTH_SCORES.clear()
    _BANK_FEATURES.clear()
    _PREVIOUS_LABELS.clear()
    _ROUTING_LOG.clear()
    _AGENT_LOG.clear()
    _PENDING_EXPLANATION = None
    return {"status": "ok"}


@app.post("/admin/clear-telemetry/{bank_id}")
def admin_clear_telemetry(bank_id: str) -> dict[str, str]:
    key = bank_id.upper()
    if key not in BANKS:
        raise HTTPException(status_code=404, detail=f"Unknown bank_id '{bank_id}'")
    clear_telemetry(key)
    _HEALTH_SCORES.pop(key, None)
    _BANK_FEATURES.pop(key, None)
    _PREVIOUS_LABELS.pop(key, None)
    return {"status": "ok", "bank_id": key}


@app.post("/pay/{bank_id}", response_model=PaymentResult)
async def pay_bank(bank_id: str) -> PaymentResult:
    """Forward a payment to a specific bank and record telemetry (health probes)."""
    key = bank_id.upper()
    if key not in BANKS:
        raise HTTPException(status_code=404, detail=f"Unknown bank_id '{bank_id}'")
    payment = await asyncio.to_thread(_pay_bank, key)
    log_result(payment.bank_id, payment.status, payment.latency_ms)
    return payment


@app.get("/health-scores", response_model=list[BankHealthScore])
def health_scores() -> list[BankHealthScore]:
    return _current_scores()


@app.post("/route-payment", response_model=RoutePaymentResponse)
async def route_payment() -> RoutePaymentResponse:
    scores = _current_scores()
    if not scores:
        raise HTTPException(status_code=503, detail="No bank health scores available")

    chosen, reason = _select_bank(scores)
    payment = await asyncio.to_thread(_pay_bank, chosen.bank_id)
    log_result(payment.bank_id, payment.status, payment.latency_ms)

    snapshot = [item.model_copy() for item in scores]
    _ROUTING_LOG.append(
        RoutingLogEntry(
            timestamp=_now(),
            chosen_bank=chosen.bank_id,
            health_scores=snapshot,
            outcome=payment.status,
            explanation=_take_pending_explanation(),
        )
    )
    return RoutePaymentResponse(
        chosen_bank=chosen.bank_id,
        reason=reason,
        score=chosen.score,
        label=chosen.label,
        health_scores=snapshot,
        payment=payment,
    )


@app.get("/routing-log", response_model=list[RoutingLogEntry])
def routing_log() -> list[RoutingLogEntry]:
    return list(_ROUTING_LOG)


@app.get("/agent-log")
def agent_log() -> list[str]:
    return list(_AGENT_LOG)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("orchestrator.main:app", host="0.0.0.0", port=8000, reload=True)
