"""Analyst agent. Explains the deterministic signal and, given a research
brief, flags where the news and the signal disagree.

Contract: receives the deterministic signal + recent prices + a research
brief, returns a strict JSON rationale. It cannot change the action. Malformed
output => fail closed (caller treats it as an error and no trade occurs;
rationale is required for the audit trail).
"""
from __future__ import annotations

import json
import os

import anthropic

MODEL = "claude-sonnet-5"

SYSTEM = """You are the Analyst agent in a paper-trading system. A deterministic
strategy has already decided the action — you may NOT change, second-guess, or
override it. Your job is to explain it, flag anomalies for the audit log, and
note any tension between the signal and the research brief you're given.

Respond with ONLY a JSON object, no markdown fences, matching exactly:
{"summary": "<2-3 sentence plain-English explanation of what the signal says and why>",
 "confidence_notes": "<1-2 sentences on data quality / context caveats>",
 "anomalies": ["<anything unusual in the recent prices, empty list if none>"],
 "tension": "<1-2 sentences on where the research brief disagrees with or complicates the signal, or null if no meaningful disagreement>"}"""


class AnalystError(Exception):
    pass


def rationale(signal_dict: dict, recent_closes: list[float], research: dict | None = None) -> dict:
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise AnalystError("Missing ANTHROPIC_API_KEY")

    client = anthropic.Anthropic(api_key=api_key)
    user_msg = json.dumps({
        "signal": signal_dict,
        "last_10_closes": recent_closes[-10:],
        "research_brief": research or {"themes": [], "risk_flags": [], "brief": "not provided"},
    })

    try:
        resp = client.messages.create(
            model=MODEL, max_tokens=600, system=SYSTEM,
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

    if set(obj.keys()) != {"summary", "confidence_notes", "anomalies", "tension"}:
        raise AnalystError(f"Analyst JSON has wrong keys: {list(obj.keys())}")
    if not isinstance(obj["summary"], str) or not isinstance(obj["confidence_notes"], str):
        raise AnalystError("summary/confidence_notes must be strings")
    if not isinstance(obj["anomalies"], list):
        raise AnalystError("anomalies must be a list")
    if obj["tension"] is not None and not isinstance(obj["tension"], str):
        raise AnalystError("tension must be a string or null")
    return obj
