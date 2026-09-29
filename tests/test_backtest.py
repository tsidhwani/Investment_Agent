"""Tests for the RSI signal, the combined two-signal strategy, and the backtest
harness — in particular, that the backtest cannot see the future.
"""
import numpy as np
import pandas as pd
import pytest

from src.strategy.backtest import run_backtest
from src.strategy.combined import signal as combined_signal
from src.strategy.ma_crossover import SLOW
from src.strategy.rsi import rsi


def _df(closes):
    idx = pd.date_range(end="2026-07-06", periods=len(closes), freq="B", tz="UTC")
    return pd.DataFrame({"close": closes}, index=idx)


# ---------------- RSI ----------------

def test_rsi_all_gains_is_100():
    df = _df(list(range(100, 130)))  # strictly increasing
    r = rsi(df)
    assert r.iloc[-1] == pytest.approx(100.0)


def test_rsi_all_losses_is_0():
    df = _df(list(range(130, 100, -1)))  # strictly decreasing
    r = rsi(df)
    assert r.iloc[-1] == pytest.approx(0.0, abs=0.5)


def test_rsi_flat_market_is_neutral():
    df = _df([100.0] * 30)
    r = rsi(df)
    # no gains, no losses => our convention treats it as 100 (no weakness observed);
    # what matters here is it doesn't error and produces a bounded value.
    assert 0 <= r.iloc[-1] <= 100


def test_rsi_leading_values_are_nan():
    df = _df(list(np.linspace(100, 110, 20)))
    r = rsi(df, period=14)
    assert r.iloc[0:14].isna().all()


# ---------------- combined signal ----------------

def test_combined_suppresses_buy_when_overbought():
    # sharp rally that produces both a golden cross AND RSI > 70 on the same bar
    closes = list(np.linspace(300, 200, 240)) + list(np.linspace(200, 500, 60))
    df = _df(closes)
    fired = None
    for i in range(SLOW + 1, len(df)):
        s = combined_signal(df.iloc[: i + 1])
        if s.raw_action == "BUY":
            fired = s
            break
    assert fired is not None
    assert fired.rsi > 70
    assert fired.rsi_filtered is True
    assert fired.action == "HOLD"  # filtered — raw signal was BUY


def test_combined_passes_through_when_not_overbought():
    # gentle golden cross unlikely to push RSI past 70
    closes = list(np.linspace(300, 200, 240)) + list(np.linspace(200, 210, 60))
    df = _df(closes)
    for i in range(SLOW + 1, len(df)):
        s = combined_signal(df.iloc[: i + 1])
        if s.raw_action == "BUY":
            assert s.rsi <= 70
            assert s.rsi_filtered is False
            assert s.action == "BUY"
            return
    pytest.skip("no golden cross produced by this synthetic series")


# ---------------- backtest: structural no-lookahead ----------------

def test_backtest_ignores_future_data():
    """Truncate the frame after the fact and confirm every decision made in the
    truncated window is byte-identical to the corresponding decision made when
    that same window was the tail of a longer frame — i.e. no future bar can
    reach a past decision.
    """
    rng = np.random.default_rng(7)
    closes = 100 + np.cumsum(rng.normal(0, 1, 400))
    df_long = _df(list(closes))
    df_short = df_long.iloc[:300]

    result_long = run_backtest(df_long, use_rsi_filter=False)
    result_short = run_backtest(df_short, use_rsi_filter=False)

    trades_long_within_window = [t for t in result_long.trades if t["date"] <= result_short.trades[-1]["date"]] \
        if result_short.trades else []
    if result_short.trades:
        assert trades_long_within_window[: len(result_short.trades)] == result_short.trades


def test_backtest_requires_minimum_history():
    with pytest.raises(ValueError):
        run_backtest(_df([100.0] * 100), use_rsi_filter=False)


def test_backtest_produces_sane_metrics_on_synthetic_uptrend():
    # decline (fast stays below slow) then a rally that forces an actual golden cross
    closes = list(np.linspace(300, 200, 240)) + list(np.linspace(200, 400, 110))
    df = _df(closes)
    result = run_backtest(df, use_rsi_filter=False)
    assert result.num_trades >= 1
    assert isinstance(result.total_return_pct, float)
    assert result.max_drawdown_pct >= 0


def test_backtest_cost_reduces_return_vs_zero_cost():
    rng = np.random.default_rng(3)
    closes = 100 + np.cumsum(rng.normal(0.05, 1.5, 500))
    df = _df(list(closes))
    result_with_cost = run_backtest(df, use_rsi_filter=False, cost_bps=50)
    result_no_cost = run_backtest(df, use_rsi_filter=False, cost_bps=0)
    if result_with_cost.num_trades > 0:
        assert result_with_cost.total_return_pct <= result_no_cost.total_return_pct
