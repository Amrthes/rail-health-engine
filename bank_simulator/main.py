"""In-memory simulator for three payment banks (A, B, C)."""

from __future__ import annotations

import asyncio
import random
from copy import deepcopy
from datetime import datetime, timezone
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(
    title="Bank Simulator",
    description="Simulates Bank A / B / C payment attempts with configurable failure rates.",
    version="0.1.0",
)

BankId = Literal["A", "B", "C"]
PaymentStatus = Literal["success", "failure", "timeout"]


class BankRates(BaseModel):
    bank_id: BankId
    name: str
    success_rate: float = Field(ge=0.0, le=1.0)
    latency_ms: float = Field(gt=0)
    timeout_rate: float = Field(ge=0.0, le=1.0)


class DegradeRequest(BaseModel):
    success_rate: float = Field(default=0.6, ge=0.0, le=1.0)
    latency_ms: float = Field(default=1500.0, gt=0)
    timeout_rate: float = Field(default=0.2, ge=0.0, le=1.0)


class PaymentResponse(BaseModel):
    bank_id: BankId
    status: PaymentStatus
    latency_ms: float
    timestamp: datetime


BASELINES: dict[str, BankRates] = {
    "A": BankRates(
        bank_id="A",
        name="Bank A",
        success_rate=0.98,
        latency_ms=150.0,
        timeout_rate=0.01,
    ),
    "B": BankRates(
        bank_id="B",
        name="Bank B",
        success_rate=0.97,
        latency_ms=180.0,
        timeout_rate=0.015,
    ),
    "C": BankRates(
        bank_id="C",
        name="Bank C",
        success_rate=0.99,
        latency_ms=120.0,
        timeout_rate=0.008,
    ),
}

BANKS: dict[str, BankRates] = deepcopy(BASELINES)


def _get_bank(bank_id: str) -> BankRates:
    bank = BANKS.get(bank_id.upper())
    if bank is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown bank_id '{bank_id}'. Use A, B, or C.",
        )
    return bank


def _sample_latency_ms(base_latency_ms: float) -> float:
    jitter_sigma = max(10.0, base_latency_ms * 0.15)
    sampled = random.gauss(base_latency_ms, jitter_sigma)
    return round(max(1.0, sampled), 2)


def _sample_status(bank: BankRates) -> PaymentStatus:
    timeout_rate = bank.timeout_rate
    success_rate = bank.success_rate
    failure_rate = max(0.0, 1.0 - success_rate - timeout_rate)
    total = success_rate + failure_rate + timeout_rate
    if total <= 0:
        return "failure"
    roll = random.random() * total
    if roll < success_rate:
        return "success"
    if roll < success_rate + failure_rate:
        return "failure"
    return "timeout"


@app.post("/pay/{bank_id}", response_model=PaymentResponse)
async def pay(bank_id: str) -> PaymentResponse:
    bank = _get_bank(bank_id)
    latency_ms = _sample_latency_ms(bank.latency_ms)
    status = _sample_status(bank)
    await asyncio.sleep(latency_ms / 1000.0)
    return PaymentResponse(
        bank_id=bank.bank_id,
        status=status,
        latency_ms=latency_ms,
        timestamp=datetime.now(timezone.utc),
    )


@app.post("/admin/degrade/{bank_id}", response_model=BankRates)
def degrade_bank(bank_id: str, body: DegradeRequest = DegradeRequest()) -> BankRates:
    bank = _get_bank(bank_id)
    patch = body
    updated = bank.model_copy(
        update={
            "success_rate": patch.success_rate,
            "latency_ms": patch.latency_ms,
            "timeout_rate": patch.timeout_rate,
        }
    )
    BANKS[bank.bank_id] = updated
    return updated


@app.post("/admin/reset", response_model=list[BankRates])
def reset_all_banks() -> list[BankRates]:
    for key in BASELINES:
        BANKS[key] = deepcopy(BASELINES[key])
    return [BANKS["A"], BANKS["B"], BANKS["C"]]


@app.post("/admin/reset/{bank_id}", response_model=BankRates)
def reset_bank(bank_id: str) -> BankRates:
    key = _get_bank(bank_id).bank_id
    BANKS[key] = deepcopy(BASELINES[key])
    return BANKS[key]


@app.get("/admin/status", response_model=list[BankRates])
def admin_status() -> list[BankRates]:
    return [BANKS["A"], BANKS["B"], BANKS["C"]]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("bank_simulator.main:app", host="0.0.0.0", port=8001, reload=True)
