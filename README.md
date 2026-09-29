# agentic-trader

An autonomous multi-agent paper-trading system. Four specialized agents
(Research, Analyst, Guardian, Reporter) sit around a deterministic strategy
and execution core, gated by hard-coded risk limits and, in bounded-autonomy
mode, by a human escalation path. Scheduled via GitHub Actions with fail-closed
error handling end to end.

**Built as a learning vehicle for agent orchestration, tool-calling,
guardrails, and human-in-the-loop patterns.** Trading is the substrate, not
the objective — see [`docs/action-plan.md`](docs/action-plan.md) for the original
spec this was built against.

**Governing principle: the agent proposes, deterministic code disposes.**
No LLM import is allowed anywhere in `src/strategy/` or `src/execution/` —
enforced by convention and checked in code review, not by tooling (see
[Architectural law](#architectural-law) below). Paper trading only
(`paper=True` is hard-coded in `src/execution/orders.py`; there is no code
path to a live order).

## Table of contents

- [What this actually does](#what-this-actually-does)
- [Architecture at a glance](#architecture-at-a-glance)
- [Repo structure](#repo-structure)
- [Setup](#setup)
- [Running it](#running-it)
- [The four agents](#the-four-agents)
- [Guardrails and fail-closed behavior](#guardrails-and-fail-closed-behavior)
- [Scheduling and autonomy](#scheduling-and-autonomy)
- [Backtest results](#backtest-results)
- [Testing](#testing)
- [Phase status](#phase-status)
- [Honest limitations](#honest-limitations)
- [Resume framing](#resume-framing)

## What this actually does

Once a day (or on demand), for each allowed ticker (SPY, QQQ):

1. Pull daily bars from Alpaca and compute a two-signal strategy: a 50/200 SMA
   crossover, filtered by RSI(14) (a golden cross is suppressed to HOLD if
   RSI is already overbought).
2. If there's a signal, pull recent headlines and have a Research agent turn
   them into a structured brief.
3. An Analyst agent explains the signal in plain English and flags any
   tension between the technical signal and the news — **it cannot change the
   action.**
4. Deterministic guardrails check position size, daily trade count, ticker
   whitelist, data freshness, and a notional ceiling. This is the real gate;
   nothing below this line runs unless it passes.
5. **HITL mode** (default, interactive): the proposal is printed and a human
   types `approve` or anything else. **Autonomous mode** (`--mode autonomous`,
   what the scheduled CI job uses): a Guardian agent reviews the full packet
   and can only return `PASS` (auto-execute) or `ESCALATE` (no trade, open a
   GitHub Issue) — it can never approve something the deterministic layer
   already rejected.
6. A paper order is placed (or not), and every stage's input/output is
   written to SQLite — the full decision trail for any day is replayable
   without re-running anything live.
7. A Reporter agent renders `docs/reports/<date>.md` and (in CI) commits it.

Every failure mode — a revoked API key, a data outage, malformed LLM output,
a kill switch — resolves to **no trade, logged reason.** See
[`docs/failure-drills.md`](docs/failure-drills.md) for five of these run live
against the actual pipeline.

## Architecture at a glance

```
                    ┌─────────────────────────────────────────────┐
                    │             src/orchestrator.py              │
                    └─────────────────────────────────────────────┘
 MarketData ──▶ Signal ──▶ ResearchBrief ──▶ Proposal ──▶ GuardrailResult ──▶ [Guardian] ──▶ Execution ──▶ Report
      │            │            │                │              │                │              │            │
 prices.py   combined.py   research.py    analyst.py     guardrails.py    guardian.py      orders.py   reporter.py
 (Alpaca)     (deterministic (Alpaca News    (1 Claude       (deterministic   (1 Claude      (Alpaca      (renders +
              MA+RSI, no LLM) + 1 Claude      call, cannot     checks, no LLM)  call, PASS/    paper       commits
                               call)          change action)                   ESCALATE only, order,      markdown)
                                                                                 never widens   no LLM)
                                                                                 a rejection)

Every stage's input/output → agent_logs (SQLite).  Every terminal outcome → runs (SQLite).
Kill switch (HALT file) and idempotency (run_id) are checked before any of the above runs.
```

Full write-up, including why each boundary is where it is: [`docs/architecture.md`](docs/architecture.md).

## Repo structure

```
agentic-trader/
├── config/
│   └── limits.yaml          # hard limits — changing these requires a git commit
├── src/
│   ├── data/prices.py       # Alpaca market data, deterministic
│   ├── strategy/            # MA crossover, RSI, combined signal, backtest — NO LLM imports
│   ├── agents/               # research.py, analyst.py, guardian.py, reporter.py — the only LLM callers
│   ├── execution/            # guardrails + order placement — NO LLM imports
│   ├── orchestrator.py       # wires the pipeline, logs every stage
│   ├── ops.py                 # kill switch + escalation notifier
│   └── storage/db.py         # SQLite: runs, agent_logs
├── tests/                     # 40+ tests, no network calls, no API keys required
├── docs/
│   ├── architecture.md
│   ├── backtest_results.md
│   ├── failure-drills.md
│   ├── reports/               # daily agent-generated reports (committed by CI)
│   └── retros/                # one retro per phase
├── .github/workflows/trading.yml   # scheduled autonomous run
├── data.sqlite                 # audit trail — committed, not gitignored (see architecture.md)
└── run.py                      # CLI entry point
```

## Setup

1. `python -m venv .venv && source .venv/bin/activate`
2. `pip install -r requirements.txt`
3. `cp .env.example .env` and fill in Alpaca **paper** keys + an Anthropic key
4. `python -m pytest tests/` — the full suite passes with no keys needed
5. `python run.py` — runs the full loop for SPY in HITL mode (needs keys)

## Running it

```bash
python run.py                              # SPY, human-approval mode (default)
python run.py --tickers SPY QQQ            # multiple tickers
python run.py --mode autonomous            # Guardian-gated auto-execution, no prompt
python run.py --notional 500               # override the fixed per-trade size
```

Sample output (HOLD day — no crossover, the common case day-to-day):

```
SPY: HOLD
  signal: {'action': 'HOLD', 'raw_action': 'HOLD', 'fast_ma': 762.01, 'slow_ma': 718.86,
           'crossed_today': False, 'rsi': 50.5, 'rsi_filtered': False, 'as_of': '2026-09-28'}
```

Sample output on a live-tested BUY day (see [`docs/retros/phase-3.md`](docs/retros/phase-3.md)
for the full manufactured-conflict test this is drawn from):

```
SPY: GUARDRAIL_BLOCKED
  analyst: The moving-average crossover signals a BUY: the fast MA has crossed above
           the slow MA today, indicating a shift to bullish momentum. RSI at 55 is
           neutral and did not filter the signal.
  tension: The research brief highlights significant geopolitical risk (Iran conflict,
           trade tensions) that could increase volatility and undermine a straightforward
           bullish technical signal.
  guardrail blocked: ['Data stale: 1449 min old']
```

## The four agents

| Agent | Input | Output | Can it decide? |
|---|---|---|---|
| **Research** (`agents/research.py`) | recent headlines (Alpaca News API) | `{themes, risk_flags, brief}` | No — pure context, never sees the signal |
| **Analyst** (`agents/analyst.py`) | signal + last 10 closes + research brief | `{summary, confidence_notes, anomalies, tension}` | No — cannot change the action |
| **Guardian** (`agents/guardian.py`) | full proposal packet, only invoked after deterministic checks pass | `{verdict: PASS \| ESCALATE, reason}` | Only to *narrow* — can never approve what the deterministic layer rejected, can never execute |
| **Reporter** (`agents/reporter.py`) | the run's outcomes | `docs/reports/<date>.md`, git commit | No — deterministic render, no LLM call at all |

Research failures are **non-fatal** (degrade to a flagged, empty brief) —
research is advisory, not a gate. Guardian failures are **fail-closed to
ESCALATE** — an unreviewable proposal goes to a human, never through.
Rationale for both in [`docs/architecture.md`](docs/architecture.md).

## Guardrails and fail-closed behavior

`src/execution/guardrails.py::check()` is a pure function — every input
(action, ticker, order size, portfolio equity, current position, trades
today, data age) is passed in explicitly, nothing is fetched internally. It
checks, in `config/limits.yaml`:

```yaml
max_position_pct: 10          # max % of portfolio equity in a single position
max_trades_per_day: 1
allowed_tickers: [SPY, QQQ]
max_data_staleness_minutes: 1440
max_order_notional_usd: 10000
```

Changing these requires a git commit — no runtime or agent path can modify
them. Any exception anywhere in the pipeline — a revoked key, a malformed LLM
response, a network timeout, an empty DataFrame — is caught and resolves to
**no order, a logged reason, `outcome=ERROR`.** Five of these failure modes
are drilled live (not just unit-tested) in
[`docs/failure-drills.md`](docs/failure-drills.md).

## Scheduling and autonomy

[`.github/workflows/trading.yml`](.github/workflows/trading.yml) runs on a
weekday cron (~market close) and on manual dispatch, in `--mode autonomous`.
Two more safety mechanisms live outside the agent pipeline entirely:

- **Kill switch:** a file named `HALT` at the repo root. `src/ops.py::is_halted()`
  is the *first* thing `orchestrator.run()` checks — before loading limits,
  before any API call. Commit that one file (from a phone, if needed) and the
  system does nothing on its next run, with zero dependency on Alpaca or
  Anthropic being reachable.
- **Idempotency:** each `runs` row is keyed by `run_id` (the UTC calendar
  date). A second trigger the same day — a scheduler double-fire, a manual
  re-run after the scheduled one already ran — checks
  `already_executed_today()` and no-ops rather than re-evaluating.

Repo secrets required for the workflow: `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`,
`ANTHROPIC_API_KEY`.

## Backtest results

`src/strategy/backtest.py` replays the strategy structurally forbidding
lookahead (a decision at day *t* only ever sees `df.iloc[:t+1]`), with a flat
5bps cost per trade. Full numbers, trade logs, and — importantly — the honest
caveats about what this backtest can't tell you, in
[`docs/backtest_results.md`](docs/backtest_results.md).

## Testing

```bash
python -m pytest tests/ -v
```

40+ tests, zero network calls, zero API keys required. Covers: strategy
signal edge cases (golden/death cross, insufficient history), RSI math,
lookahead-bias prevention in the backtest (proven by diffing decisions across
differently-truncated frames, not just asserted), all eight guardrail
branches, and fail-closed parsing/validation for every agent (Analyst,
Research, Guardian) — malformed JSON, wrong keys, wrong types, missing API
keys all covered.

## Phase status

- [x] **Phase 1** — proposes/disposes loop, single agent, human approval. `v0.1`
- [x] **Phase 2** — backtest harness, RSI second signal. `v0.2`
- [x] **Phase 3** — four-agent split, orchestrator, SQLite replay log. `v0.3`
- [x] **Phase 4** — GitHub Actions scheduling, bounded autonomy, kill switch,
      idempotency, five live-run failure drills. `v1.0`

Per-phase retros (design decisions, trade-offs, what surprised the build) in
[`docs/retros/`](docs/retros/).

## Honest limitations

Worth saying plainly, because an interview conversation that surfaces these
unprompted is more credible than one that doesn't:

- **Not yet 10 days of live unattended CI operation.** The workflow, kill
  switch, and idempotency are all implemented and drilled; the actual
  elapsed-time track record starts once repo secrets are configured and the
  schedule goes live. See [`docs/retros/phase-4.md`](docs/retros/phase-4.md).
- **The backtest is one instrument, one trailing window, no parameter
  search** — deliberately, to stay out of curve-fitting, but that means the
  numbers in `docs/backtest_results.md` are not a performance claim.
- **`data.sqlite` is a single committed SQLite file**, not a real database —
  the right trade-off for one writer at this scale (see
  [`docs/architecture.md`](docs/architecture.md)), but a real production
  system would need something else.
- **Real money is explicitly out of scope.** `paper=True` is hard-coded; there
  is no code path to a live order, by design, and this repo isn't meant to
  grow one without a separate risk plan.

## Resume framing

> Designed and operated an autonomous multi-agent trading operations system
> (Claude, Python, Alpaca API): four specialized agents with deterministic
> guardrails and human-in-the-loop escalation, scheduled via GitHub Actions
> with fail-closed error handling and agent-driven reporting through Git.
