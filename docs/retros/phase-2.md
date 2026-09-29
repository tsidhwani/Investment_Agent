# Retro — Phase 2: backtest harness

**Tag:** `v0.2`

## What shipped

`src/strategy/rsi.py` (Wilder's RSI-14, pure), `src/strategy/combined.py` (MA
crossover filtered by RSI overbought), `src/strategy/backtest.py` (walk-forward
replay, flat 5bps cost, results rendered to `docs/backtest_results.md`).

## Design decisions and why

- **No-lookahead is enforced structurally, not by convention.** The backtest
  loop calls the signal function on `df.iloc[:i+1]` — a genuinely truncated
  frame — rather than computing the signal on the full frame and just
  "deciding not to look ahead." `test_backtest_ignores_future_data` proves
  this by running the same series at two different lengths and diffing the
  decisions in the overlapping window; if a future bar ever leaked backward,
  that test would catch it, not just a code review.
- **RSI became a filter on the primary signal, not an independent signal
  with its own vote.** The action plan calls for "two signals that can
  disagree" — the version here is one signal (MA crossover) that a second
  signal (RSI) can *suppress* but never *originate*. That's a narrower
  interpretation than a true two-vote system, chosen because a suppress-only
  filter is unambiguous to reason about and test, whereas two independently
  voting signals need a tie-breaking policy that would itself need
  justifying. The genuine two-source tension the plan is really after shows
  up in Phase 3 instead, between the technical signal and the Research
  agent's news brief — that's a richer, more realistic disagreement than
  RSI-vs-MA on the same price series would have been anyway.

## The honest caveat (per the phase's own definition of done)

Section §3 of the action plan requires being able to name one concrete way
the backtest could still be lying. Here: **the window is whatever trailing
~4 years happened to be available**, and that period is dominated by one
extended bull run — the MA-crossover-only variant's 3 trades include a single
golden cross that rode most of a multi-year uptrend. A strategy that looks
good riding one long uptrend on one index ETF says very little about how a
50/200 crossover performs across a genuine bear regime or chop, and this
backtest doesn't attempt to sample one. See `docs/backtest_results.md` for
the numbers and the full caveats section generated alongside them.
