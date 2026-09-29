# Backtest Results

Data: SPY daily bars, 2022-06-17 to 2026-09-28 (1273 bars). Cost: 5 bps per trade.
RSI overbought filter threshold: 70.0.

Decisions at day *t* use only bars through day *t* — no future data is
visible to the signal at any step (enforced structurally: the backtest
slices `df.iloc[:i+1]` before calling the signal function, so there is
no code path by which a later bar can reach an earlier decision).

| Metric | MA crossover only | MA crossover + RSI filter |
|---|---|---|
| Total return | +60.10% | +29.22% |
| Buy & hold return (same window) | +109.26% | +109.26% |
| Max drawdown | 19.00% | 19.00% |
| Number of trades | 3 | 2 |
| Win rate (round trips) | +100.00% | +100.00% |

## Trade log — MA crossover only

| Date | Side | Price | Return |
|---|---|---|---|
| 2023-02-02 | BUY | 416.78 | — |
| 2025-04-14 | SELL | 539.12 | +29.35% |
| 2025-07-01 | BUY | 617.65 | — |

## Trade log — MA crossover + RSI filter

| Date | Side | Price | Return |
|---|---|---|---|
| 2023-02-02 | BUY | 416.78 | — |
| 2025-04-14 | SELL | 539.12 | +29.35% |

## Honest caveats

- **Single instrument.** This is SPY only; a strategy that looks reasonable on
  one large-cap index ETF says little about robustness elsewhere.
- **Regime dependence.** The window above is whatever trailing period was
  available at generation time — it may be dominated by one bull or bear
  regime and not represent how a 50/200 crossover behaves in a chop.
- **No parameter search was run.** 50/200/RSI-70 are the spec's defaults,
  used as-is. That's deliberate (see the project's anti-goal on curve-fitting),
  but it also means these numbers are not a claim that these are good parameters.
- **Costs are a flat 5bps estimate**, not real slippage or bid/ask spread.
