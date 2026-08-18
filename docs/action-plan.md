# Agentic Paper-Trading System — Full Build Spec & Action Plan

**Owner:** Tapan Sidhwani
**Primary goal:** Learn agentic systems (orchestration, tool-calling, guardrails, HITL patterns). Trading is the substrate, not the objective.
**Asset class:** US stocks/ETFs (SPY, QQQ, plus 2–3 sector ETFs later)
**Execution:** Alpaca paper trading API
**How to use this doc:** This is written as an executable spec. Each phase has explicit tasks, acceptance criteria, and a "definition of done." Feed a phase at a time to your coding model (Claude Code / Cursor). Do not feed the whole doc at once and ask it to build everything — you will get a half-working monolith.

---

## 0. Strategic decisions — resolved

These were the open judgment calls. Here are the recommended positions so the plan is executable. Override any of them consciously, not by drift.

1. **Framework:** Start with the **Claude Agent SDK**. Migrate to LangGraph only in Phase 4, and only if you want the explicit state-machine experience. Trigger to migrate: you find yourself fighting the SDK to express conditional flows between agents. Porting is a legitimate learning exercise but is strictly optional — treat it as Phase 6 stretch material, not core.
2. **Agent boundaries:** Four agents, not five. Research, Analyst (wraps the deterministic signal + writes rationale), Guardian (risk/validation), Reporter. Execution is NOT an agent — order placement is deterministic code gated by Guardian's approval. Making execution an "agent" is theater; there is nothing for an LLM to reason about at the moment of placing a validated order.
3. **HITL boundary:** Phases 1–3 require manual approval for every trade (the system proposes; you type "approve" or click a button). Phase 4 introduces bounded autonomy: trades within all guardrails auto-execute; anything unusual escalates. This deliberately over-indexes on approval early to build the muscle.
4. **Phase completion metric:** Each phase ends with (a) the acceptance criteria below met, (b) a short written retro in `/docs/retros/` — what you learned, what surprised you — and (c) a tagged release on GitHub. If you can't write the retro, you didn't learn it; go back.
5. **Strategy complexity:** Two-signal minimum by Phase 3 (MA crossover + RSI filter). One signal is too hollow for Guardian and Analyst to have real work; three or more drags you into quant land. Two signals that can disagree gives the agents genuine tension to reason about.
6. **Real money:** **Out of scope for this plan.** Revisit only after 60+ days of stable autonomous paper operation, and treat it as a new project with its own risk plan. Do not let it pressure any decision here.
7. **Failure philosophy:** **Fail closed, always.** Any error, stale data, API timeout, or ambiguity → the system does nothing and logs why. "Do nothing" is always a safe state for a long-only ETF paper account.
8. **Cost envelope:** Daily cadence (one run after market close, one pre-open) keeps token costs trivial — likely under $10–20/month with Sonnet-class models for the agents. Do not use Opus-class models for routine agent runs; reserve them for authoring code.

---

## 1. Repo & environment setup (Day 0 — do this yourself, ~1 hour)

- [ ] Create GitHub repo `agentic-trader` (private). Initialize with README, `.gitignore` (Python), MIT license.
- [ ] Create Alpaca account → generate **paper trading** API keys. Never generate live keys during this project.
- [ ] Create Anthropic API key (for the agent layer at runtime — separate from your Claude Code auth).
- [ ] Local setup: Python 3.11+, `uv` or `venv`, install: `alpaca-py`, `anthropic` (or `claude-agent-sdk`), `pandas`, `python-dotenv`, `pytest`.
- [ ] Secrets: `.env` file locally (gitignored), GitHub Actions secrets later. Keys never appear in code or logs.

**Target repo structure (build toward this; Phase 1 only needs a subset):**

```
agentic-trader/
├── config/
│   └── limits.yaml          # hard limits: max position %, max trades/day, tickers whitelist
├── src/
│   ├── data/                # market data pulls (Alpaca data API)
│   ├── strategy/            # deterministic signals ONLY — no LLM imports allowed here
│   ├── agents/              # research.py, analyst.py, guardian.py, reporter.py
│   ├── execution/           # order placement, deterministic, gated
│   ├── orchestrator.py      # the loop that wires it together
│   └── storage/             # SQLite models: trades, signals, agent_logs, daily_reports
├── tests/
├── docs/
│   ├── retros/              # per-phase written retros
│   └── architecture.md
├── .github/workflows/       # Phase 4: scheduled runs
└── run.py                   # entry point
```

**Architectural law (enforce in code review):** nothing in `src/strategy/` or `src/execution/` may import an LLM client. Agents propose; deterministic code disposes.

---

## 2. Phase 1 — The proposes/disposes loop (single agent, end to end)

**Skill target:** tool-calling, structured LLM output, the wrap-don't-replace pattern.

Tasks for your coding model:
1. `src/data/prices.py`: fetch last 250 daily bars for SPY from Alpaca data API. Handle market holidays. Return a DataFrame. Raise a typed error on stale/missing data.
2. `src/strategy/ma_crossover.py`: pure function `signal(df) -> {"action": "BUY"|"SELL"|"HOLD", "fast_ma": float, "slow_ma": float, "crossed_today": bool}` using 50/200 SMA. Unit tests with synthetic data covering: golden cross, death cross, no-cross, insufficient history.
3. `src/agents/analyst.py`: one Claude call. Input: the signal dict + last 10 days of prices. Output: a strict JSON rationale `{"summary": str, "confidence_notes": str, "anomalies": [str]}`. The agent may NOT change the action. Validate the JSON; on parse failure, fail closed.
4. `config/limits.yaml`: `max_position_pct: 10`, `max_trades_per_day: 1`, `allowed_tickers: [SPY]`, `max_data_staleness_minutes: 1440`.
5. `src/execution/orders.py`: `place_order(action, qty)` against Alpaca paper. Only callable if a `GuardrailResult(passed=True)` object is supplied. In Phase 1, guardrails are a simple deterministic function `check(action, portfolio, limits) -> GuardrailResult` (position size, trade count, ticker whitelist, data freshness).
6. `run.py`: pull data → compute signal → analyst rationale → guardrail check → **print proposal and wait for you to type `approve`** → place paper order → write everything to SQLite.

**Acceptance criteria / definition of done:**
- One command runs the full loop and places (or correctly declines to place) a paper trade.
- Killing the network mid-run, feeding stale data, or breaking the JSON output all result in *no order* and a clear log line.
- Tests pass. Retro written. Tag `v0.1`.

**Anti-goals:** no multi-agent, no scheduler, no second ticker, no UI.

---

## 3. Phase 2 — Backtest harness (deterministic only)

**Skill target:** honest evaluation, lookahead-bias awareness. No LLM anywhere in this phase.

1. `src/strategy/backtest.py`: replay the MA crossover over 5 years of SPY dailies. Decisions at day *t* may only use data through day *t−1* (enforce structurally — pass a truncated frame, don't trust discipline). Apply a flat 5 bps cost per trade.
2. Output: total return vs buy-and-hold, max drawdown, number of trades, win rate. Write results to `docs/backtest_results.md`.
3. Add the RSI(14) filter as a second signal (e.g., suppress BUY when RSI > 70). Backtest both variants side by side.

**Definition of done:** you can explain, in your retro, one concrete way this backtest could still be lying to you (regime dependence, single-instrument survivorship, parameter overfit — pick the one you actually saw). Tag `v0.2`.

**Why this phase exists even though the goal is agentic systems:** Guardian and Analyst need a strategy whose behavior you actually understand, or their outputs are unfalsifiable noise. Two days max. Do not tune parameters beyond one pass — that's the quant rabbit hole this project explicitly avoids.

---

## 4. Phase 3 — Multi-agent split + orchestrator

**Skill target:** the core of the project. Role separation, agent-to-agent handoffs, structured state, escalation.

1. **Research agent** (`agents/research.py`): given tickers + date, pulls recent headlines (Alpaca news API or an RSS pull) and produces a structured brief: `{"ticker": str, "themes": [str], "risk_flags": [str], "brief": str}`. This is the agent with real open-ended work — it's where you'll learn prompt/tool design.
2. **Analyst agent**: now consumes both the deterministic signal dict AND the research brief. New output field: `"tension": str | null` — where the news and the signal disagree. Still cannot change the action.
3. **Guardian agent**: two stages. Stage 1: deterministic checks from Phase 1 (unchanged, code). Stage 2: an LLM review of the full proposal packet that can only do one of two things — `PASS` or `ESCALATE(reason)`. It can never approve something the deterministic layer rejected, and it cannot execute. Escalations go to you.
4. **Reporter agent**: end-of-run, writes a markdown daily report (positions, actions, rationale, escalations) to `docs/reports/YYYY-MM-DD.md` and commits it to a `reports` branch via the GitHub API. This is your agent-driven-Git rep.
5. `orchestrator.py`: explicit pipeline with typed state passed between stages: `MarketData → Signal → ResearchBrief → Proposal → GuardrailResult → Execution → Report`. Every stage writes its input/output to `agent_logs` in SQLite so you can replay any day.
6. Add QQQ as a second ticker. Update `limits.yaml`.

**Acceptance criteria:**
- A full run produces a committed daily report with all four agents' outputs traceable in SQLite.
- Manufacture a conflict (e.g., feed the research agent a fake bearish headline on a BUY day) and verify the Analyst surfaces `tension` and Guardian escalates rather than silently passing.
- You can diagram the state flow from memory. Retro. Tag `v0.3`.

---

## 5. Phase 4 — Autonomy, scheduling, and fail-closed operations

**Skill target:** running an agent system unattended. This is what separates a demo from a system.

1. GitHub Actions workflow: cron at ~4:30 pm ET market days, runs the loop, commits the report. Alpaca keys + Anthropic key as repo secrets.
2. **Bounded autonomy:** trades that pass all deterministic checks AND Guardian returns `PASS` now auto-execute. Any `ESCALATE` → no trade + a GitHub Issue is opened automatically tagging you (this is your escalation inbox).
3. **Idempotency & failure drills:** a run ID per day; a second trigger on the same day must no-op. Deliberately break things and confirm fail-closed behavior: revoke the Alpaca key, truncate the price data, make the Analyst return malformed JSON. Each drill = no trade + logged reason + (where sensible) an Issue.
4. **Kill switch:** a `HALT` file in the repo root (or a repo variable) that the orchestrator checks first and exits on. You can stop the system from your phone by committing one file.
5. Let it run unattended for 10 market days. Your only job is reading reports and responding to escalations.

**Acceptance criteria:** 10 consecutive scheduled runs with zero manual intervention except escalations; at least 3 failure drills documented; kill switch tested. Retro. Tag `v1.0`. **At v1.0 this is a complete, resume-ready project regardless of what happens next.**

---

## 6. Phase 5 (optional stretch) — Depth work, pick at most one

- **LangGraph port:** rebuild the orchestrator as an explicit graph with conditional edges (Guardian escalation as a branch). Best choice if the goal is framework breadth.
- **Agent-proposed strategy changes:** a monthly "Strategist" agent that reviews performance and opens a PR proposing a parameter change — which must pass the backtest harness in CI before you can merge. This is the most advanced pattern here (agent → PR → automated eval → human merge) and the most impressive to talk about.
- **Evaluation harness:** replay 30 days of logged runs against modified agent prompts and diff the outputs. Teaches agent evals, an underrated professional skill.

Real money remains out of scope. Revisit as a separate project after 60+ days of stable v1.0 operation.

---

## 7. How to feed this to your coding model

- One phase per session. Paste the phase section + the repo structure + the architectural law.
- Ask it to plan file-by-file before writing code, and to write tests alongside.
- After each phase: you personally re-read `orchestrator.py` and `guardian` code and confirm you could rewrite them from scratch. If you can't, have the model explain them until you can — that's the actual learning, and it's the part no one can outsource.

## 8. Resume framing (write this down now so the target is clear)

"Designed and operated an autonomous multi-agent trading operations system (Claude Agent SDK, Python, Alpaca API): four specialized agents with deterministic guardrails and human-in-the-loop escalation, scheduled via GitHub Actions with fail-closed error handling and agent-driven reporting through Git. 10+ days of unattended operation."

Everything in this plan exists to make that sentence true.
