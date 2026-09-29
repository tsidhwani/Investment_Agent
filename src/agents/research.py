"""Research agent. Pulls recent headlines and produces a structured brief.

This is the agent with genuinely open-ended work: raw headlines in, a
structured judgment call out. It cannot see the trading signal and cannot
place or veto trades — its only output is context for the Analyst and
Guardian.

Design choice: research failure is NON-FATAL. A missing/failed research step
degrades the brief (empty themes, a RESEARCH_UNAVAILABLE risk flag) rather
than aborting the run, because research is advisory context, not a gate —
only the deterministic guardrails and (Phase 4) Guardian's PASS/ESCALATE can
gate execution. A human or Guardian reviewing a degraded brief can weigh that
absence themselves. See docs/architecture.md.
"""
from __future__ import annotations

import json
import os

import anthropic

MODEL = "claude-sonnet-5"
NEWS_LOOKBACK = 8

SYSTEM = """You are the Research agent in a paper-trading system. You are given
recent headlines for one ticker. Summarize them into a structured brief. You
do not know the trading signal and you have no opinion on what action to take.

Respond with ONLY a JSON object, no markdown fences, matching exactly:
{"themes": ["<2-5 short recurring themes across the headlines>"],
 "risk_flags": ["<anything that reads as a material risk or catalyst, empty list if none>"],
 "brief": "<2-4 sentence neutral summary a trader could skim>"}"""


class ResearchError(Exception):
    pass


def brief(ticker: str) -> dict:
    """Returns {"ticker", "themes", "risk_flags", "brief", "headline_count"}.

    Never raises for a degraded-but-safe result (no headlines, LLM failure):
    those cases produce a brief with an explicit RESEARCH_UNAVAILABLE flag.
    Only truly unexpected internal errors propagate.
    """
    try:
        headlines = _fetch_headlines(ticker)
    except Exception as e:
        return _degraded(ticker, f"RESEARCH_UNAVAILABLE: news fetch failed ({e})")

    if not headlines:
        return _degraded(ticker, "RESEARCH_UNAVAILABLE: no recent headlines")

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return _degraded(ticker, "RESEARCH_UNAVAILABLE: missing ANTHROPIC_API_KEY")

    try:
        client = anthropic.Anthropic(api_key=api_key)
        user_msg = json.dumps({"ticker": ticker, "headlines": headlines})
        resp = client.messages.create(
            model=MODEL, max_tokens=500, system=SYSTEM,
            messages=[{"role": "user", "content": user_msg}],
        )
        text = "".join(b.text for b in resp.content if b.type == "text").strip()
        obj = _parse(text)
    except Exception as e:
        return _degraded(ticker, f"RESEARCH_UNAVAILABLE: LLM call/parse failed ({e})")

    obj["ticker"] = ticker
    obj["headline_count"] = len(headlines)
    return obj


def _fetch_headlines(ticker: str, limit: int = NEWS_LOOKBACK) -> list[str]:
    from alpaca.data.historical.news import NewsClient
    from alpaca.data.requests import NewsRequest

    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise ResearchError("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY")

    client = NewsClient(key, secret)
    news = client.get_news(NewsRequest(symbols=ticker, limit=limit))
    articles = news.data.get("news", [])
    return [a.headline for a in articles if getattr(a, "headline", None)]


def _parse(text: str) -> dict:
    text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        raise ResearchError(f"Research agent returned non-JSON: {e}")

    if set(obj.keys()) != {"themes", "risk_flags", "brief"}:
        raise ResearchError(f"Research JSON has wrong keys: {list(obj.keys())}")
    if not isinstance(obj["themes"], list) or not isinstance(obj["risk_flags"], list):
        raise ResearchError("themes/risk_flags must be lists")
    if not isinstance(obj["brief"], str):
        raise ResearchError("brief must be a string")
    return obj


def _degraded(ticker: str, reason: str) -> dict:
    return {
        "ticker": ticker, "themes": [], "risk_flags": [reason],
        "brief": "No research available for this run.", "headline_count": 0,
    }
