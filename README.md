# agentic-trader

Autonomous multi-agent paper-trading system. Learning vehicle for agent
orchestration, guardrails, and human-in-the-loop patterns.

**Governing principle: the agent proposes, deterministic code disposes.**
No LLM imports allowed in `src/strategy/` or `src/execution/`. Paper trading
only (`paper=True` is hard-coded).

## Setup
1. `python -m venv .venv && source .venv/bin/activate`
2. `pip install -r requirements.txt`
3. `cp .env.example .env` and fill in Alpaca **paper** keys + Anthropic key
4. `python -m pytest tests/` — 16 tests should pass with no keys needed
5. `python run.py` — runs the full loop (needs keys)

## Phase status
- [x] Phase 1: proposes/disposes loop (this code)
- [ ] Phase 2: backtest harness
- [ ] Phase 3: multi-agent split (Research / Analyst / Guardian / Reporter)
- [ ] Phase 4: scheduled autonomy, fail-closed ops, kill switch

See `docs/action-plan.md` for the full spec.
