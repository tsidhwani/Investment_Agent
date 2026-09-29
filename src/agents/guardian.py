"""Guardian agent. Two stages, deliberately asymmetric in power.

Stage 1 (`src.execution.guardrails.check`) is deterministic code and is the
real gate: position size, trade count, ticker whitelist, data freshness,
notional ceiling. Nothing reaches Stage 2 unless Stage 1 already passed.

Stage 2 (this module) is an LLM review of the full proposal packet — signal,
Analyst rationale/tension, Research brief. It can only return PASS or
ESCALATE(reason). It CANNOT approve something Stage 1 rejected (the caller
never invokes it in that case — see orchestrator.py), it cannot change the
action, and it cannot execute. This makes Guardian strictly a narrowing
function: the deterministic layer can reject what Guardian would pass, but
Guardian can never reverse a deterministic rejection.

Fail-closed default: any parse/call failure resolves to ESCALATE, not PASS.
An LLM you can't understand is exactly the case that should go to a human.
"""
from __future__ import annotations

import json
import os

import anthropic

MODEL = "claude-sonnet-5"

SYSTEM = """You are the Guardian agent in a paper-trading system, the final
review before a trade auto-executes. A deterministic risk layer has already
passed this proposal — your job is judgment the deterministic checks can't
express: does anything in this packet (the rationale, flagged anomalies, the
research brief's risk flags, tension between signal and news) make this trade
look like it should go to a human instead of auto-executing?

You may not change the action and you may not reject on grounds the
deterministic layer already checks (position size, trade count, ticker
whitelist, staleness, notional ceiling) — assume those are fine, that's not
your job. Escalate only for judgment calls: a genuine, material tension
between the signal and the research, a flagged anomaly that looks serious, or
anything that reads as an unusual/manipulated data situation.

Respond with ONLY a JSON object, no markdown fences, matching exactly:
{"verdict": "PASS" or "ESCALATE",
 "reason": "<why, 1-2 sentences. Required and non-empty if ESCALATE, empty string if PASS>"}"""


class GuardianError(Exception):
    pass


class GuardianVerdict:
    PASS = "PASS"
    ESCALATE = "ESCALATE"


def review(proposal: dict) -> dict:
    """proposal: {"ticker", "signal", "rationale", "research"} — the full packet.

    Returns {"verdict": "PASS"|"ESCALATE", "reason": str}. Never raises for
    LLM failures — those fail closed to ESCALATE with the failure reason, since
    an un-reviewable proposal must not silently auto-execute.
    """
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return {"verdict": GuardianVerdict.ESCALATE, "reason": "Guardian unavailable: missing ANTHROPIC_API_KEY"}

    try:
        client = anthropic.Anthropic(api_key=api_key)
        resp = client.messages.create(
            model=MODEL, max_tokens=300, system=SYSTEM,
            messages=[{"role": "user", "content": json.dumps(proposal, default=str)}],
        )
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        return _parse(text)
    except Exception as e:
        return {"verdict": GuardianVerdict.ESCALATE, "reason": f"Guardian call/parse failed, failing closed: {e}"}


def _parse(text: str) -> dict:
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise GuardianError(f"Guardian returned non-JSON: {e}")

    if set(obj.keys()) != {"verdict", "reason"}:
        raise GuardianError(f"Guardian JSON has wrong keys: {list(obj.keys())}")
    if obj["verdict"] not in (GuardianVerdict.PASS, GuardianVerdict.ESCALATE):
        raise GuardianError(f"Guardian verdict not PASS/ESCALATE: {obj['verdict']}")
    if obj["verdict"] == GuardianVerdict.ESCALATE and not obj["reason"]:
        raise GuardianError("Guardian ESCALATE requires a non-empty reason")
    return obj
