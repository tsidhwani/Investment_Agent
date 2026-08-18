"""Order execution. Deterministic. No LLM imports.

place_order refuses to run without a passing GuardrailResult. This is the
'disposes' half of 'the agent proposes, deterministic code disposes'.
"""
from __future__ import annotations

import os

from src.execution.guardrails import GuardrailResult


class ExecutionError(Exception):
    pass


def get_trading_client():
    from alpaca.trading.client import TradingClient

    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise ExecutionError("Missing Alpaca credentials")
    # paper=True is hard-coded. Going live is out of scope for this codebase.
    return TradingClient(key, secret, paper=True)


def get_account_snapshot() -> dict:
    """Equity, current SPY position notional, and today's trade count context."""
    client = get_trading_client()
    acct = client.get_account()
    positions = {p.symbol: float(p.market_value) for p in client.get_all_positions()}
    return {"equity": float(acct.equity), "positions": positions}


def place_order(
    ticker: str, action: str, notional: float, guardrail: GuardrailResult
) -> dict:
    if not isinstance(guardrail, GuardrailResult) or not guardrail.passed:
        raise ExecutionError(f"Refusing order without passing guardrail: {guardrail}")

    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest

    client = get_trading_client()
    side = OrderSide.BUY if action == "BUY" else OrderSide.SELL
    req = MarketOrderRequest(
        symbol=ticker, notional=round(notional, 2), side=side, time_in_force=TimeInForce.DAY
    )
    order = client.submit_order(req)
    return {"order_id": str(order.id), "status": str(order.status), "symbol": ticker,
            "side": action, "notional": notional}
