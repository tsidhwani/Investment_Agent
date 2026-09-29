# Architecture

This document is the deep reference. `README.md` is the pitch; this is the
"how does it actually work and why is it built this way" companion — the
thing to reread before an interview where someone asks "walk me through it"
or "why did you do X instead of Y."

## 1. The governing law

> The agent proposes, deterministic code disposes.

Concretely: `src/strategy/` and `src/execution/` never import `anthropic`.
Every module that calls an LLM lives in `src/agents/` and has a single,
narrow contract — usually "explain this" or "PASS/ESCALATE this," never
"decide this." This isn't enforced by a linter (a real version of this
project would add an import-graph check in CI); it's enforced by review and
by keeping the boundary obvious from file layout alone. The cheapest way to
audit it: `grep -rl anthropic src/` should only ever return files under
`src/agents/`.

Why this matters more than it sounds like it should: an LLM call anywhere in
the decision path means every trade's justification is "the model said so,"
which is unfalsifiable and un-debuggable. Keeping the signal and the
execution gate pure functions means every trade (or non-trade) has a
reproducible, inspectable reason, and the LLM calls are strictly load-bearing
for *explanation and judgment calls*, never for *arithmetic or policy*.

## 2. Pipeline

```
run.py (CLI) ──▶ src/orchestrator.py::run(tickers, mode)
                       │
                       ▼
              is_halted()?  ──yes──▶ return SKIPPED_HALTED for every ticker, no API calls at all
                       │no
                       ▼
              load_limits()  (config/limits.yaml)
                       │
         ┌─────────────┴──────────────┐
         │   per ticker, sequentially   │
         └─────────────┬──────────────┘
                       ▼
   mode=autonomous?  already_executed_today(run_id, ticker)?  ──yes──▶ SKIPPED_DUPLICATE
                       │no
                       ▼
   [1] fetch_daily_bars(ticker)              src/data/prices.py       (Alpaca, deterministic)
                       ▼
   [2] combined_signal(df)                   src/strategy/combined.py (MA crossover × RSI filter, deterministic)
                       │
              action == HOLD? ──yes──▶ log_run(HOLD), done
                       │no
                       ▼
   [3] research.brief(ticker)                src/agents/research.py  (Alpaca News + 1 Claude call — NON-FATAL)
                       ▼
   [4] analyst.rationale(signal, closes, research)  src/agents/analyst.py  (1 Claude call — cannot change action)
                       ▼
   [5] guardrails.check(...)                 src/execution/guardrails.py  (deterministic — THE real gate)
                       │
                 passed? ──no──▶ log_run(GUARDRAIL_BLOCKED), done
                       │yes
                       ▼
        mode == "hitl"?                              mode == "autonomous"?
              │                                              │
         print proposal,                          guardian.review(packet)      src/agents/guardian.py
         input() 'approve'                                   │
              │                                     verdict != PASS? ──yes──▶ log_run(ESCALATED), ops.escalate(), done
              │no ──▶ log_run(DECLINED), done                │no
              │yes                                            │
              └──────────────────┬─────────────────────────────┘
                                 ▼
   [6] place_order(...)                       src/execution/orders.py  (deterministic, requires passed GuardrailResult)
                                 ▼
                        log_run(EXECUTED)

   after all tickers: reporter.write_report(run_id, outcomes)   src/agents/reporter.py  (deterministic render + optional commit)
```

Every numbered stage above also calls `log_agent_stage(run_id, ticker, stage,
input, output)`, writing to the `agent_logs` SQLite table independent of the
summary row in `runs`. This is what "replay any day" means in practice:
`SELECT * FROM agent_logs WHERE run_id = '2026-09-28' ORDER BY id` gives the
full stage-by-stage trace for that day without re-running anything live.

## 3. Module contracts

### `src/strategy/ma_crossover.py` — deterministic, no LLM

```python
signal(df: pd.DataFrame) -> Signal
# Signal = {action: BUY|SELL|HOLD, fast_ma, slow_ma, crossed_today, as_of}
```
50/200 SMA. BUY on a golden cross on the latest bar, SELL on a death cross,
HOLD otherwise. Raises `ValueError` if `len(df) < 201`.

### `src/strategy/rsi.py` — deterministic, no LLM

```python
rsi(df: pd.DataFrame, period: int = 14) -> pd.Series
```
Wilder's smoothing (EMA with α=1/period, not a simple rolling mean — the
standard RSI definition). First 14 values are `NaN`.

### `src/strategy/combined.py` — deterministic, no LLM

```python
signal(df: pd.DataFrame, rsi_overbought: float = 70.0) -> CombinedSignal
```
Calls `ma_crossover.signal()` and `rsi.rsi()` independently, then applies one
rule: a raw BUY is suppressed to HOLD if same-bar RSI > 70. This is the
signal the rest of the system actually consumes — `ma_crossover.signal()`
alone is never called outside this module and the backtest's "plain" variant.

### `src/strategy/backtest.py` — deterministic, no LLM

```python
run_backtest(df: pd.DataFrame, use_rsi_filter: bool, cost_bps: float = 5) -> BacktestResult
```
Walk-forward. At step `i`, only `df.iloc[:i+1]` is ever passed to the signal
function — see §6 for why this is tested structurally, not just by
convention.

### `src/agents/research.py` — the only place Alpaca News is called

```python
brief(ticker: str) -> dict
# {ticker, themes: [str], risk_flags: [str], brief: str, headline_count: int}
```
Fetches up to 8 recent headlines via `alpaca.data.historical.news.NewsClient`,
then one Claude call turns them into the structured brief. **Never raises for
a degraded-but-safe outcome** — no headlines, a fetch error, a missing API
key, or an LLM/parse failure all produce `{themes: [], risk_flags:
["RESEARCH_UNAVAILABLE: ..."], brief: "No research available...", ...}`
rather than propagating. See §5 for why this is the one agent allowed to fail
soft.

### `src/agents/analyst.py`

```python
rationale(signal_dict: dict, recent_closes: list[float], research: dict | None) -> dict
# {summary, confidence_notes, anomalies: [str], tension: str | None}
```
One Claude call. Strict JSON validated by exact key-set match — extra keys
are rejected, not ignored, because an LLM adding an unrequested field is
exactly the kind of silent scope creep a system built around "the agent
cannot decide" needs to catch. Any parse failure raises `AnalystError`, which
the orchestrator treats as fail-closed (`outcome=ERROR`, no trade).

### `src/execution/guardrails.py` — deterministic, no LLM, the real gate

```python
check(action, ticker, order_notional, portfolio_equity,
      current_position_notional, trades_today, data_age_minutes, limits) -> GuardrailResult
```
Pure function — every input is passed explicitly, nothing is fetched inside
`check()` itself. Checks (in `config/limits.yaml`): ticker whitelist, daily
trade count, data staleness, notional ceiling, resulting position size as a
percent of equity, and non-positive equity. `GuardrailResult(passed=False)`
is the *only* way any downstream stage learns a proposal is invalid — there's
no separate "is this ok" check anywhere else.

### `src/agents/guardian.py` — Stage 2 only, only after Stage 1 passes

```python
review(proposal: dict) -> dict   # {verdict: "PASS" | "ESCALATE", reason: str}
```
Only ever invoked from inside `if gr.passed:` in the orchestrator — there is
no call site where Guardian's LLM output can reach execution without the
deterministic check already having passed. It is structurally a narrowing
function: it can turn a deterministic PASS into a human escalation, never the
reverse. Fails closed to `ESCALATE` (not `PASS`) on any API/parse error — see
§5.

### `src/execution/orders.py` — deterministic, no LLM

```python
place_order(ticker, action, notional, guardrail: GuardrailResult) -> dict
```
Refuses to run (`ExecutionError`) unless handed an actual `GuardrailResult`
with `passed=True`. `paper=True` is hard-coded in `get_trading_client()` —
there is no parameter, env var, or code path that produces a live order.

### `src/agents/reporter.py` — no LLM call at all

```python
write_report(run_id: str, entries: list[dict], commit: bool = False) -> Path
```
Deterministic markdown render of already-generated agent outputs — nothing
here "writes," it transcribes. `commit=False` by default (see §7 for why);
the CI workflow explicitly opts in.

### `src/orchestrator.py`

Wires all of the above per §2. Contains no trading logic of its own — every
decision boundary lives in the module that owns it.

### `src/ops.py`

`is_halted()` (kill switch) and `escalate()` (GitHub Issue in CI, stdout
locally). Deliberately outside both `src/strategy/` and `src/agents/` — these
aren't trading logic and aren't agent logic, they're operational concerns
that need to work even when everything else is broken.

## 4. Storage

```sql
CREATE TABLE runs (
    id, ts, run_id,              -- run_id = UTC calendar date, the idempotency key
    ticker, signal_json, rationale_json,
    guardrail_passed, guardrail_reasons,
    approved,                     -- human approval (hitl) or Guardian PASS (autonomous)
    order_json,
    outcome                       -- EXECUTED | DECLINED | GUARDRAIL_BLOCKED | ESCALATED
                                   -- | ERROR | HOLD | SKIPPED_HALTED | SKIPPED_DUPLICATE
);

CREATE TABLE agent_logs (
    id, ts, run_id, ticker,
    stage,                        -- data | signal | research | analyst | guardrail | guardian | execution
    input_json, output_json
);
```

One row per ticker per day in `runs` (the summary); one row per pipeline
stage per ticker per day in `agent_logs` (the full trace). `_migrate()` in
`src/storage/db.py` additively `ALTER TABLE`s in the `run_id` column for any
DB created before it existed — schema changes here are additive-only, on
purpose, since this file's whole value proposition is being a durable log.

**`data.sqlite` is committed to git, not gitignored.** This is worth flagging
explicitly because it's the least conventional choice in the repo. The
reasoning: idempotency (`already_executed_today`) and "replay any day" both
require state that survives between runs, and on GitHub-hosted runners every
scheduled job starts from a fresh `actions/checkout` — a gitignored DB would
silently reset every day, which would make both of those claims false the
moment this runs unattended. A single small SQLite file with one writer, at
this scale, is a reasonable trade-off (binary diffs are ugly but tiny; there's
no concurrent-writer problem because the workflow has `concurrency:
cancel-in-progress: false` and only one job runs at a time). A "real" system
handling more than a personal paper account would swap this for a hosted
database without touching any call site in `src/storage/db.py` — the module
boundary is exactly where that swap would happen.

## 5. Fail-closed philosophy, concretely

"Fail closed" isn't a slogan here — it maps to specific, deliberate default
choices, each of which trades a little bit of uptime for never silently doing
the wrong thing:

| Failure | Resolves to | Why this default |
|---|---|---|
| Data fetch fails / stale / short | `DataError` → `outcome=ERROR`, no trade | Nothing downstream can be trusted without valid data |
| Analyst returns malformed JSON | `AnalystError` → `outcome=ERROR`, no trade | The rationale is required for the audit trail; if you can't parse it, you don't have it |
| **Research fails** | **degraded brief, run continues** | The one deliberate exception — research is advisory, not a gate (see below) |
| Guardian API/parse fails | `{"verdict": "ESCALATE", ...}` — run continues to "no trade + notify" | An unreviewable proposal must not silently auto-execute; ESCALATE, not PASS, is the safe unknown-state default |
| Deterministic guardrail fails | `outcome=GUARDRAIL_BLOCKED`, no trade | This is the actual gate — no agent output can override it |
| `HALT` file present | every ticker `SKIPPED_HALTED`, zero API calls made | Checked before anything else, including `load_limits()` |
| Duplicate same-day trigger (autonomous) | `SKIPPED_DUPLICATE` | A scheduler double-fire must not double-trade |
| Any other exception | generic `except Exception` → `outcome=ERROR`, no trade | The backstop — no failure mode is allowed to reach execution un-caught |

**Why Research is the exception:** every other agent failure blocks the
trade because every other agent's output is either required for the audit
trail (Analyst) or is itself the gate (Guardian). Research's output is pure
context — nothing downstream is authorized to execute *because* research
succeeded, and nothing is blocked *because* it's present. A transient news-API
hiccup blocking an otherwise fully-guarded, fully-reviewed trade would be
fail-closed in letter but not in spirit: it would just be a strategy that
trades less often for reasons unrelated to risk. The flag it leaves behind
(`RESEARCH_UNAVAILABLE`) is visible to the human approver in `hitl` mode and
to Guardian in `autonomous` mode — the absence of research is information,
not silence.

## 6. Proving the backtest can't see the future

`src/strategy/backtest.py::run_backtest` slices `df.iloc[:i+1]` before every
call to the signal function — there is no code path by which a later bar can
reach an earlier decision, because the later bars are never in the frame the
signal function receives.

This is tested, not just asserted: `test_backtest_ignores_future_data`
(`tests/test_backtest.py`) runs the same price series at two different
lengths (300 bars vs. 400 bars) and diffs the trade decisions made within the
overlapping window. If a future bar ever leaked into an earlier decision, the
short run and the long run would diverge inside that window, and the test
would fail. This is a stronger guarantee than "we reviewed the code and it
looks right" — it's a property test of the actual no-lookahead invariant.

## 7. Trade-offs and alternatives considered

A few places where the implementation deliberately diverges from — or
narrows — the original spec, and why:

- **Reporter commits via `git` CLI locally, not the GitHub REST API.** The
  spec describes pushing to a dedicated `reports` branch via the API on every
  run. Doing a live git operation as a side effect of local development would
  mean every debugging session risks writing to repo history unintentionally
  — which is exactly what happened once during this build (see
  `docs/retros/phase-3.md`) before `write_report`'s `commit` default was
  changed from `True` to `False`. The fix: `write_report()` never commits
  unless explicitly told to, and *pushing* only ever happens inside the CI
  workflow, which is the one context where "commit and push automatically"
  is actually the intended behavior.
- **RSI is a filter on the MA signal, not an independently-voting second
  signal.** A suppress-only filter (`BUY → HOLD` if overbought, never the
  reverse) is unambiguous to reason about and test. Two signals that can
  independently vote BUY/SELL/HOLD need a tie-breaking policy that would
  itself need justifying — and the more interesting "two sources of truth
  that can genuinely disagree" pattern the spec is really after shows up one
  layer up anyway, between the technical signal and the Research agent's news
  brief (surfaced as the Analyst's `tension` field).
- **Guardian fails closed to `ESCALATE`, never to a silent block or a crash.**
  Considered: raising an exception (fail closed via `outcome=ERROR`, same as
  Analyst). Rejected because an unreviewable-but-otherwise-clean proposal
  (deterministic checks already passed!) escalating to a human is more useful
  than it disappearing into a generic error log — the human gets a proposal
  to look at, not just a stack trace.
- **`config/limits.yaml` staleness window (`max_data_staleness_minutes:
  1440`) is exactly one trading day.** With daily bars fetched once after
  close, "stale" and "normal" are only ~a few hours apart late in the trading
  day — this was discovered directly while live-testing the pipeline (see
  `docs/failure-drills.md` / `docs/retros/phase-1.md`), not anticipated in
  advance. Left as-is rather than loosened, because it's correctly modeling
  the real constraint (this system should run shortly after close) rather
  than a bug to paper over.
- **CI cron is pinned to EST, not DST-aware.** GitHub Actions cron is UTC-only.
  A ~1 hour drift during EDT was accepted and documented in the workflow file
  rather than adding a timezone-aware scheduler for a personal paper-trading
  project.
