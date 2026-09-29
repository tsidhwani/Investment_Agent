# Retro — Phase 1: the proposes/disposes loop

**Tag:** `v0.1`

## What shipped

`src/data/prices.py` (Alpaca bars + staleness validation), `src/strategy/ma_crossover.py`
(pure 50/200 SMA crossover), `src/agents/analyst.py` (one Claude call, strict-JSON
rationale, cannot change the action), `src/execution/guardrails.py` +
`src/execution/orders.py` (deterministic checks gate a paper order), `run.py`
(pulls data → signal → rationale → guardrails → human `approve` prompt → order
→ SQLite log).

## Design decisions and why

- **The signal is a pure function of a DataFrame, not a class with state.**
  Nothing about a moving-average crossover needs memory between calls — it's
  a function of the input window. Keeping it pure made the four unit tests
  (golden cross, death cross, flat, insufficient history) trivial to write
  with synthetic data and no mocking.
- **The Analyst's output schema is validated by exact key-set match, not
  duck-typing.** `set(obj.keys()) != {...}` rejects extra keys as well as
  missing ones. An LLM adding a friendly extra field ("note": "...") is
  exactly the kind of silent scope creep that should fail loud in a system
  whose whole premise is "the agent cannot decide."
- **Guardrails take every input as an explicit argument, not a client it
  reaches out and fetches itself.** `check(action, ticker, order_notional,
  portfolio_equity, ...)` is a pure function. This is what makes it possible
  to unit-test eight guardrail scenarios in milliseconds with no network.

## What would bite someone extending this

The `max_data_staleness_minutes: 1440` limit is exactly one trading day. Once
daily bars are used, "staleness" is inherent — by late afternoon the most
recent bar is already close to that ceiling. This is fine for the intended
cadence (one run shortly after close) and became directly relevant later: see
`docs/failure-drills.md` and the Phase 4 retro on `data_age_minutes`.
