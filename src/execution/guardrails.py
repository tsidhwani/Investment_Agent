"""Deterministic guardrails. ARCHITECTURAL LAW: no LLM imports in this package.

Every order must carry a GuardrailResult(passed=True) produced here.
There is no other path to execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(frozen=True)
class GuardrailResult:
    passed: bool
    reasons: list[str] = field(default_factory=list)  # populated on failure


def load_limits(path: str | Path = "config/limits.yaml") -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def check(
    action: str,
    ticker: str,
    order_notional: float,
    portfolio_equity: float,
    current_position_notional: float,
    trades_today: int,
    data_age_minutes: float,
    limits: dict,
) -> GuardrailResult:
    """Pure function. Every argument is supplied by deterministic code."""
    reasons: list[str] = []

    if action not in ("BUY", "SELL"):
        reasons.append(f"Non-tradeable action: {action}")

    if ticker not in limits["allowed_tickers"]:
        reasons.append(f"{ticker} not in allowed_tickers whitelist")

    if trades_today >= limits["max_trades_per_day"]:
        reasons.append(f"Daily trade limit reached ({trades_today})")

    if data_age_minutes > limits["max_data_staleness_minutes"]:
        reasons.append(f"Data stale: {data_age_minutes:.0f} min old")

    if order_notional > limits["max_order_notional_usd"]:
        reasons.append(
            f"Order ${order_notional:,.0f} exceeds ceiling ${limits['max_order_notional_usd']:,}"
        )

    if action == "BUY" and portfolio_equity > 0:
        resulting_pct = 100 * (current_position_notional + order_notional) / portfolio_equity
        if resulting_pct > limits["max_position_pct"]:
            reasons.append(
                f"Resulting position {resulting_pct:.1f}% exceeds max {limits['max_position_pct']}%"
            )

    if portfolio_equity <= 0:
        reasons.append("Portfolio equity unavailable or non-positive")

    return GuardrailResult(passed=not reasons, reasons=reasons)
