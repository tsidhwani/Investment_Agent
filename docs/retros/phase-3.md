# Retro — Phase 3: multi-agent split + orchestrator

**Tag:** `v0.3`

## What shipped

`src/agents/research.py` (Alpaca News → structured brief), `src/agents/analyst.py`
extended with a `tension` field, `src/agents/guardian.py` (two-stage: the
Phase 1 deterministic `check()` is Stage 1 and is unchanged; a new LLM
PASS/ESCALATE review is Stage 2), `src/agents/reporter.py` (renders
`docs/reports/<run_id>.md`), `src/orchestrator.py` (wires
`MarketData → Signal → ResearchBrief → Proposal → GuardrailResult →
[Guardian] → Execution → Report`, every stage logged to `agent_logs` in
SQLite). QQQ added to `config/limits.yaml`.

## Design decisions and why

- **Research failure is non-fatal.** Every other agent in this system, on
  failure, causes the whole run to fail closed. Research is the one
  exception: a failed news fetch or a malformed brief degrades to
  `{"themes": [], "risk_flags": ["RESEARCH_UNAVAILABLE: ..."], ...}` rather
  than aborting. The reasoning: research is advisory context, not a gate —
  only the deterministic guardrails and Guardian's verdict can actually
  authorize or block a trade, and a human or Guardian reviewing a proposal
  with an explicit `RESEARCH_UNAVAILABLE` flag can weigh that absence
  themselves. Making it fatal would mean a transient news-API hiccup blocks
  an otherwise-clean, fully-guarded trade for no safety benefit.
- **Guardian is a narrowing function, never a widening one.** Stage 2 (the
  LLM) is only ever invoked *after* Stage 1 (deterministic) has already
  passed — see `orchestrator.py::_run_one`, where `guardian.review(...)` sits
  inside the `if gr.passed:` branch. There is no code path where Guardian's
  LLM output can override a deterministic rejection. This mirrors the
  Analyst's constraint (cannot change the action) one layer up the pipeline.
- **Guardian fails closed to ESCALATE, not PASS.** A missing API key, a
  network error, or unparseable JSON from Guardian all resolve to
  `{"verdict": "ESCALATE", "reason": "Guardian unavailable/failed: ..."}`
  rather than raising and aborting the run, and rather than defaulting to
  PASS. An unreviewable proposal is exactly the case that should reach a
  human, so "I couldn't evaluate this" is encoded as the same outcome as "I
  evaluated this and it's concerning" — never as "fine, go ahead."

## Acceptance criteria: the manufactured-conflict test

The phase's acceptance criteria call for manufacturing a conflict and
verifying Guardian escalates rather than silently passing. Run live against
two hand-built proposals with identical BUY signals but different context:

```
CLEAN PROPOSAL  (neutral RSI, quiet news)
  -> {"verdict": "PASS", "reason": ""}

RISKY PROPOSAL  (RSI 89, unexplained 12% spike, same-day SEC fraud
                 investigation + trading halts in the research brief)
  -> {"verdict": "ESCALATE",
      "reason": "RSI of 89 signals extreme overbought conditions, and
       there's an unexplained 12% price spike alongside a same-day SEC
       fraud investigation and trading halts — a serious signal-vs-news
       conflict and possible data anomaly that warrants human review
       before auto-executing a BUY."}
```

Guardian distinguished the two correctly on a single live call each, with no
retries or prompt tuning needed to get there.

## What's simplified vs. the original spec

The spec describes the Reporter committing to a `reports` branch via the
GitHub REST API. This implementation commits locally via the `git` CLI
instead — same agent-driven-git pattern, but pushing is left to the CI
workflow (Phase 4) rather than happening on every interactive run. Doing a
live `git push` as a side effect of local development/testing is the kind of
surprising, hard-to-reverse action worth keeping out of the hot path; see
`docs/architecture.md` for the full reasoning.
