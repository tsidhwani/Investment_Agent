"""Analyst agent. The ONLY module in Phase 1 allowed to import an LLM client.

Contract: receives the deterministic signal + recent prices, returns a strict
JSON rationale. It cannot change the action. Malformed output => fail closed
(caller treats it as an error and no trade occurs... rationale is required
for the audit trail).
"""
from __future__ import annotations

import json
import os

import anthropic

MODEL = "claude-sonnet-4-6"

SYSTEM = """You are the Analyst agent in a paper-trading system. A deterministic
strategy has already decided the action — you may NOT change, second-guess, or
override it. Your job is to explain and to flag anomalies for the audit log.

Respond with ONLY a JSON object, no markdown fences, matching exactly:
{"summary": "<2-3 sentence plain-English explanation of what the signal says and why>",
 "confidence_notes": "<1-2 sentences on data quality / context caveats>",
 "anomalies": ["<anything unusual in the recent prices, empty list if none>"]}"""


class AnalystError(Exception):
    pass


def rationale(signal_dict: dict, recent_closes: list[float]) -> dict:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise AnalystError("Missing ANTHROPIC_API_KEY")

    client = anthropic.Anthropic(api_key=api_key)
    user_msg = json.dumps({"signal": signal_dict, "last_10_closes": recent_closes[-10:]})

    try:
        resp = client.messages.create(
            model=MODEL, max_tokens=500, system=SYSTEM,
            messages=[{"role": "user", "content": user_msg}],
        )
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception as e:
        raise AnalystError(f"LLM call failed: {e}")

    return _parse(text)


def _parse(text: str) -> dict:
    """Strict validation. Any deviation => AnalystError => fail closed upstream."""
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise AnalystError(f"Analyst returned non-JSON: {e}")

    if set(obj.keys()) != {"summary", "confidence_notes", "anomalies"}:
        raise AnalystError(f"Analyst JSON has wrong keys: {list(obj.keys())}")
    if not isinstance(obj["summary"], str) or not isinstance(obj["confidence_notes"], str):
        raise AnalystError("summary/confidence_notes must be strings")
    if not isinstance(obj["anomalies"], list):
        raise AnalystError("anomalies must be a list")
    return obj
