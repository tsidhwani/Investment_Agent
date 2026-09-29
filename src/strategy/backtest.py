"""Backtest harness. Deterministic, no LLM anywhere in this module.

Walk-forward replay of the MA crossover, with and without the RSI filter.
Decisions at day t may only see data through day t (the bar itself is closed
by definition — daily bars are only known after market close) and never any
future bar. This is enforced structurally: the signal at index i is computed
from `df.iloc[:i+1]` only, never the full frame.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from src.strategy.combined import RSI_OVERBOUGHT, signal as combined_signal
from src.strategy.ma_crossover import SLOW, signal as ma_signal

COST_BPS = 5  # flat round-trip-agnostic cost per trade, in basis points


@dataclass
class BacktestResult:
    variant: str
    total_return_pct: float
    buy_hold_return_pct: float
    max_drawdown_pct: float
    num_trades: int
    win_rate_pct: float | None
    trades: list[dict] = field(default_factory=list)
    equity_curve: list[float] = field(default_factory=list)


def run_backtest(df: pd.DataFrame, use_rsi_filter: bool, cost_bps: float = COST_BPS) -> BacktestResult:
    """Replay across `df`. Long-only, fully-in-or-fully-out on SPY notional.

    Structural no-lookahead: at step i we only ever pass `df.iloc[:i+1]` to the
    signal function, so nothing past "today" can influence today's decision.
    """
    if len(df) < SLOW + 2:
        raise ValueError(f"Need >= {SLOW + 2} bars for a walk-forward backtest, got {len(df)}")

    equity = 1.0
    equity_curve: list[float] = []
    position = 0  # 0 = flat, 1 = long
    entry_price: float | None = None
    trades: list[dict] = []

    closes = df["close"]

    for i in range(SLOW, len(df)):
        window = df.iloc[: i + 1]  # only data through "today" (index i)
        price_today = float(closes.iloc[i])

        if use_rsi_filter:
            sig = combined_signal(window)
            action = sig.action
        else:
            sig = ma_signal(window)
            action = sig.action

        # mark-to-market today's move before acting on today's freshly-formed signal
        if position == 1 and i > SLOW:
            prev_price = float(closes.iloc[i - 1])
            equity *= price_today / prev_price

        if action == "BUY" and position == 0:
            equity *= 1 - cost_bps / 10_000
            position = 1
            entry_price = price_today
            trades.append({"date": str(df.index[i].date()), "side": "BUY", "price": price_today})
        elif action == "SELL" and position == 1:
            equity *= 1 - cost_bps / 10_000
            trades.append({
                "date": str(df.index[i].date()), "side": "SELL", "price": price_today,
                "return_pct": round(100 * (price_today / entry_price - 1), 3) if entry_price else None,
            })
            position = 0
            entry_price = None

        equity_curve.append(equity)

    total_return_pct = 100 * (equity - 1)
    buy_hold_return_pct = 100 * (float(closes.iloc[-1]) / float(closes.iloc[SLOW]) - 1)

    peak = equity_curve[0] if equity_curve else 1.0
    max_dd = 0.0
    for e in equity_curve:
        peak = max(peak, e)
        max_dd = max(max_dd, 100 * (peak - e) / peak)

    round_trips = [t for t in trades if t["side"] == "SELL" and t["return_pct"] is not None]
    wins = [t for t in round_trips if t["return_pct"] > 0]
    win_rate = 100 * len(wins) / len(round_trips) if round_trips else None

    return BacktestResult(
        variant="ma_crossover+rsi_filter" if use_rsi_filter else "ma_crossover",
        total_return_pct=round(total_return_pct, 2),
        buy_hold_return_pct=round(buy_hold_return_pct, 2),
        max_drawdown_pct=round(max_dd, 2),
        num_trades=len(trades),
        win_rate_pct=round(win_rate, 1) if win_rate is not None else None,
        trades=trades,
        equity_curve=equity_curve,
    )


def render_report(df: pd.DataFrame, plain: BacktestResult, filtered: BacktestResult) -> str:
    start, end = df.index[SLOW].date(), df.index[-1].date()
    lines = [
        "# Backtest Results",
        "",
        f"Data: SPY daily bars, {start} to {end} ({len(df)} bars). Cost: {COST_BPS} bps per trade.",
        f"RSI overbought filter threshold: {RSI_OVERBOUGHT}.",
        "",
        "Decisions at day *t* use only bars through day *t* — no future data is",
        "visible to the signal at any step (enforced structurally: the backtest",
        "slices `df.iloc[:i+1]` before calling the signal function, so there is",
        "no code path by which a later bar can reach an earlier decision).",
        "",
        "| Metric | MA crossover only | MA crossover + RSI filter |",
        "|---|---|---|",
        f"| Total return | {plain.total_return_pct:+.2f}% | {filtered.total_return_pct:+.2f}% |",
        f"| Buy & hold return (same window) | {plain.buy_hold_return_pct:+.2f}% | {filtered.buy_hold_return_pct:+.2f}% |",
        f"| Max drawdown | {plain.max_drawdown_pct:.2f}% | {filtered.max_drawdown_pct:.2f}% |",
        f"| Number of trades | {plain.num_trades} | {filtered.num_trades} |",
        f"| Win rate (round trips) | {_fmt_pct(plain.win_rate_pct)} | {_fmt_pct(filtered.win_rate_pct)} |",
        "",
        "## Trade log — MA crossover only",
        "",
        "| Date | Side | Price | Return |",
        "|---|---|---|---|",
    ]
    for t in plain.trades:
        lines.append(f"| {t['date']} | {t['side']} | {t['price']:.2f} | {_fmt_pct(t.get('return_pct'))} |")

    lines += [
        "",
        "## Trade log — MA crossover + RSI filter",
        "",
        "| Date | Side | Price | Return |",
        "|---|---|---|---|",
    ]
    for t in filtered.trades:
        lines.append(f"| {t['date']} | {t['side']} | {t['price']:.2f} | {_fmt_pct(t.get('return_pct'))} |")

    lines += [
        "",
        "## Honest caveats",
        "",
        "- **Single instrument.** This is SPY only; a strategy that looks reasonable on",
        "  one large-cap index ETF says little about robustness elsewhere.",
        "- **Regime dependence.** The window above is whatever trailing period was",
        "  available at generation time — it may be dominated by one bull or bear",
        "  regime and not represent how a 50/200 crossover behaves in a chop.",
        "- **No parameter search was run.** 50/200/RSI-70 are the spec's defaults,",
        "  used as-is. That's deliberate (see the project's anti-goal on curve-fitting),",
        "  but it also means these numbers are not a claim that these are good parameters.",
        "- **Costs are a flat 5bps estimate**, not real slippage or bid/ask spread.",
    ]
    return "\n".join(lines) + "\n"


def _fmt_pct(v: float | None) -> str:
    return "—" if v is None else f"{v:+.2f}%"


if __name__ == "__main__":  # pragma: no cover
    from dotenv import load_dotenv
    load_dotenv()
    from src.data.prices import fetch_daily_bars

    df = fetch_daily_bars("SPY", lookback_days=365 * 5 + 30)
    plain = run_backtest(df, use_rsi_filter=False)
    filtered = run_backtest(df, use_rsi_filter=True)
    report = render_report(df, plain, filtered)
    with open("docs/backtest_results.md", "w") as f:
        f.write(report)
    print(report)
