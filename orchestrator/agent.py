"""Anthropic-backed plain-English explanations for routing decisions."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")
load_dotenv()

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 150
_CLIENT = None


def _client():
    global _CLIENT
    if _CLIENT is None:
        from anthropic import Anthropic

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set (load it via .env)")
        _CLIENT = Anthropic(api_key=api_key)
    return _CLIENT


def _format_bank(entry: Mapping[str, Any]) -> str:
    features = entry.get("features") or {}
    success = features.get("success_rate_60s")
    timeout = features.get("timeout_rate_60s")
    latency = features.get("avg_latency_60s")
    volume = features.get("request_volume_60s")
    parts = [
        f"Bank {entry.get('bank_id')}: label={entry.get('label')}, "
        f"health_score={entry.get('score')}"
    ]
    if success is not None:
        parts.append(f"success_rate_60s={float(success):.2%}")
    if timeout is not None:
        parts.append(f"timeout_rate_60s={float(timeout):.2%}")
    if latency is not None:
        parts.append(f"avg_latency_60s={float(latency):.0f}ms")
    if volume is not None:
        parts.append(f"request_volume_60s={volume}")
    prev = entry.get("previous_label")
    if prev and prev != entry.get("label"):
        parts.append(f"label_change={prev}->{entry.get('label')}")
    return "; ".join(parts)


def explain_routing_decision(
    health_scores: Sequence[Mapping[str, Any]],
    routing_decision: Mapping[str, Any],
) -> str:
    """Return a 1–2 sentence explanation of why traffic was routed this way."""
    score_lines = "\n".join(_format_bank(entry) for entry in health_scores)
    chosen = routing_decision.get("chosen_bank")
    reason = routing_decision.get("reason")
    chosen_score = routing_decision.get("score")
    chosen_label = routing_decision.get("label")
    prompt = (
        "You are a payment-rail incident assistant. Write 1-2 short sentences "
        "of plain English for an operator. Mention the specific metric shifts "
        "(success rate, timeout rate, latency) that matter, which bank was "
        "chosen, and what happens until the degraded bank recovers. No markdown, "
        "no bullet points, no preamble.\n\n"
        f"Current health:\n{score_lines}\n\n"
        f"Routing decision: send new payments to Bank {chosen} "
        f"(score={chosen_score}, label={chosen_label}). Reason: {reason}."
    )
    message = _client().messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": prompt}],
    )
    texts = [
        block.text.strip()
        for block in message.content
        if getattr(block, "type", None) == "text" and getattr(block, "text", None)
    ]
    explanation = " ".join(texts).strip()
    if not explanation:
        raise RuntimeError("Anthropic returned an empty explanation")
    return explanation
