"""Tests for the deterministic core: strategy signal + guardrails + analyst parsing."""
import numpy as np
import pandas as pd
import pytest

from src.agents.analyst import AnalystError, _parse
from src.execution.guardrails import check
from src.strategy.ma_crossover import SLOW, signal

LIMITS = {
    "max_position_pct": 10, "max_trades_per_day": 1, "allowed_tickers": ["SPY"],
    "max_data_staleness_minutes": 1440, "max_order_notional_usd": 10000,
}


def _df(closes):
    idx = pd.date_range(end="2026-07-06", periods=len(closes), freq="B", tz="UTC")
    return pd.DataFrame({"close": closes}, index=idx)


def test_golden_cross_buys():
    # Long decline (fast below slow), then sharp rally to force fast above slow today
    closes = list(np.linspace(300, 200, 240)) + list(np.linspace(200, 400, 60))
    df = _df(closes)
    # find the crossing day: walk forward until signal fires
    fired = None
    for i in range(SLOW + 1, len(df)):
        s = signal(df.iloc[:i])
        if s.action == "BUY":
            fired = s
            break
    assert fired is not None and fired.crossed_today


def test_death_cross_sells():
    closes = list(np.linspace(200, 400, 240)) + list(np.linspace(400, 150, 60))
    df = _df(closes)
    fired = None
    for i in range(SLOW + 1, len(df)):
        s = signal(df.iloc[:i])
        if s.action == "SELL":
            fired = s
            break
    assert fired is not None and fired.crossed_today


def test_flat_market_holds():
    df = _df([100.0] * 260)
    assert signal(df).action == "HOLD"


def test_insufficient_history_raises():
    with pytest.raises(ValueError):
        signal(_df([100.0] * 150))


# ---------------- guardrails ----------------

def _ok_kwargs(**over):
    kw = dict(action="BUY", ticker="SPY", order_notional=1000, portfolio_equity=100_000,
              current_position_notional=0, trades_today=0, data_age_minutes=60, limits=LIMITS)
    kw.update(over)
    return kw


def test_guardrail_passes_clean_order():
    assert check(**_ok_kwargs()).passed


def test_guardrail_blocks_hold():
    r = check(**_ok_kwargs(action="HOLD"))
    assert not r.passed


def test_guardrail_blocks_unlisted_ticker():
    assert not check(**_ok_kwargs(ticker="TSLA")).passed


def test_guardrail_blocks_daily_limit():
    assert not check(**_ok_kwargs(trades_today=1)).passed


def test_guardrail_blocks_stale_data():
    assert not check(**_ok_kwargs(data_age_minutes=99999)).passed


def test_guardrail_blocks_oversize_position():
    r = check(**_ok_kwargs(order_notional=9000, current_position_notional=5000))
    # (9000+5000)/100000 = 14% > 10%
    assert not r.passed


def test_guardrail_blocks_notional_ceiling():
    assert not check(**_ok_kwargs(order_notional=20000)).passed


def test_guardrail_blocks_zero_equity():
    assert not check(**_ok_kwargs(portfolio_equity=0)).passed


# ---------------- analyst output validation ----------------

def test_analyst_parse_valid():
    obj = _parse('{"summary": "s", "confidence_notes": "c", "anomalies": [], "tension": null}')
    assert obj["anomalies"] == []
    assert obj["tension"] is None


def test_analyst_parse_strips_fences():
    obj = _parse(
        '```json\n{"summary": "s", "confidence_notes": "c", "anomalies": ["x"], "tension": "t"}\n```'
    )
    assert obj["anomalies"] == ["x"]
    assert obj["tension"] == "t"


def test_analyst_parse_rejects_wrong_keys():
    with pytest.raises(AnalystError):
        _parse('{"summary": "s", "action": "SELL EVERYTHING"}')


def test_analyst_parse_rejects_non_json():
    with pytest.raises(AnalystError):
        _parse("I think you should buy!")


def test_analyst_parse_rejects_bad_tension_type():
    with pytest.raises(AnalystError):
        _parse('{"summary": "s", "confidence_notes": "c", "anomalies": [], "tension": 5}')
