# Failure Drills

Phase 4's acceptance criteria call for documented failure drills that prove
the fail-closed philosophy actually holds, not just that it's written down.
Each of these was run against the live pipeline (real Alpaca paper
credentials, real Anthropic API, `mode="autonomous"`) on 2026-09-28/29, not
just unit-tested in isolation. Commands are reproducible as written.

## 1. Revoked Alpaca credentials

**Setup:** overwrite `ALPACA_API_KEY` / `ALPACA_SECRET_KEY` with garbage values
before calling `orchestrator.run(...)`.

**Observed:** the data layer's HTTP call to Alpaca returns `401 Authorization
Required`; `fetch_daily_bars` raises `DataError`; the orchestrator's
`except (DataError, ...)` branch catches it, logs `outcome=ERROR` with the
reason, and returns without calling the Analyst, Guardian, or execution layer
at all.

```
SPY ERROR | Alpaca data fetch failed for SPY: 401 Authorization Required
```

**Result:** no order. Fail-closed confirmed at the earliest possible stage —
a bad key never even reaches the strategy layer.

## 2. Truncated price data

**Setup:** monkeypatch `fetch_daily_bars` to return 50 bars instead of the
200+ the 50/200 MA crossover requires, simulating a data-provider outage that
degrades rather than fails outright (the more dangerous failure mode — a
clean HTTP error is easy to catch; a *short but valid-looking* DataFrame is
the case that actually needs a structural guard).

**Observed:** `src.strategy.ma_crossover.signal` raises `ValueError("Need >=
201 bars, got 50")`. This isn't one of the orchestrator's named exception
types, so it falls through to the generic `except Exception` branch — still
fail-closed, but logged as `unexpected:` rather than a typed reason:

```
SPY ERROR | unexpected: Need >= 201 bars, got 50
```

**Result:** no order. Caught the way it should be, but the log message is
less informative than it could be — a fair thing to tighten (wrap as a typed
`DataError` at the call site) rather than a safety gap, since the outcome is
already correct.

## 3. Malformed Analyst JSON

**Setup:** monkeypatch `rationale()` to raise `AnalystError("Analyst returned
non-JSON: ...")`, simulating the LLM ignoring the strict-JSON system prompt.

**Observed:**

```
SPY ERROR | Analyst returned non-JSON: Expecting value: line 1 column 1 (char 0)
```

**Result:** no order. This is the direct test of the project's central claim
— the Analyst explains, it never gets a vote, and if its output can't even be
parsed, the run stops before guardrails or Guardian ever see anything.

## 4. Kill switch (`HALT` file)

**Setup:** `touch HALT` at the repo root, then call `orchestrator.run(...)`
for two tickers.

**Observed:**

```
HALT file present — orchestrator exiting before any data pull or trade.
SPY SKIPPED_HALTED
QQQ SKIPPED_HALTED
```

**Result:** the halt check runs *before* `load_limits()`, before any Alpaca or
Anthropic call — committing one file from a phone is enough to stop the
system, with zero API calls made. `rm HALT` (or reverting the commit) resumes
normal operation on the next scheduled run.

## 5. Idempotency — duplicate same-day trigger

**Setup:** run the orchestrator for SPY twice in a row on the same UTC date
(simulating a scheduler double-fire or a manual re-run after a scheduled one).

**Observed:**

```
--- first trigger ---
SPY HOLD
--- second trigger, same day ---
SPY SKIPPED_DUPLICATE
```

**Result:** `already_executed_today(run_id, ticker)` checks `runs` for any
terminal outcome already recorded for `(run_id, ticker)` and short-circuits
before touching data, agents, or the account. This only applies in
`mode="autonomous"` — `hitl` mode is expected to be re-run manually during
development and isn't gated the same way.

## What these drills don't cover yet

- **A real Alpaca outage (5xx / timeout)**, as opposed to an auth error —
  same code path (`DataError`), not independently drilled.
- **A genuinely stale-but-valid bar** (market data provider returns old data
  without erroring) — covered by `validate_bars`'s staleness check and by
  `guardrails.check`'s `data_age_minutes` gate, but not drilled end-to-end here.
- **Guardian escalation → GitHub Issue creation** — `src/ops.py::escalate`
  was exercised locally (falls back to printing, since `GITHUB_ACTIONS` isn't
  set outside CI); the `gh issue create` path itself only runs inside the
  Actions workflow and hasn't yet fired for a real escalation in production.
