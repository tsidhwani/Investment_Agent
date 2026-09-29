"""The pipeline: MarketData -> Signal -> ResearchBrief -> Proposal ->
GuardrailResult -> Execution -> Report.

Two modes:
  - "hitl"       (Phases 1-3 default): every trade that clears the deterministic
                  guardrails is printed as a proposal and waits for a human to
                  type 'approve'. No Guardian LLM stage.
  - "autonomous" (Phase 4): trades that clear the deterministic guardrails AND
                  get a Guardian PASS auto-execute. Any ESCALATE, or any
                  deterministic block, means no trade — and ESCALATE also fires
                  a human notification (src.ops.escalate). Idempotent per
                  calendar day per ticker.

Every stage's input/output is written to `agent_logs` (src.storage.db) keyed
by run_id + ticker, so any day's decisions can be replayed and inspected
stage-by-stage without re-running anything live.

This module orchestrates; it contains no trading logic of its own beyond the
data → signal → research → analyst → guardrail → (guardian) → execution wiring
already defined in src/strategy, src/agents, src/execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from src.agents import guardian as guardian_mod
from src.agents.analyst import AnalystError, rationale
from src.agents.reporter import write_report
from src.agents.research import brief as research_brief
from src.data.prices import DataError, fetch_daily_bars
from src.execution.guardrails import check as guardrail_check, load_limits
from src.execution.orders import ExecutionError, get_account_snapshot, place_order
from src.ops import escalate, is_halted
from src.storage.db import already_executed_today, log_agent_stage, log_run
from src.strategy.combined import signal as combined_signal


@dataclass
class TickerOutcome:
    ticker: str
    outcome: str  # EXECUTED | DECLINED | GUARDRAIL_BLOCKED | ESCALATED | ERROR | HOLD | SKIPPED_*
    signal: dict | None = None
    research: dict | None = None
    rationale: dict | None = None
    guardrail: dict | None = None
    guardian: dict | None = None
    order: dict | None = None
    error: str | None = None

    def to_report_entry(self) -> dict:
        return {
            "ticker": self.ticker, "outcome": self.outcome, "signal": self.signal,
            "research": self.research, "rationale": self.rationale,
            "guardrail": self.guardrail, "guardian": self.guardian, "order": self.order,
        }


def run(
    tickers: list[str],
    mode: str = "hitl",
    order_notional: float = 1000.0,
    approve_fn: Callable[[str], bool] | None = None,
    write_report_file: bool = True,
    commit_report: bool = False,
) -> list[TickerOutcome]:
    if mode not in ("hitl", "autonomous"):
        raise ValueError(f"Unknown mode: {mode}")

    run_id = datetime.now(timezone.utc).date().isoformat()

    if is_halted():
        print("HALT file present — orchestrator exiting before any data pull or trade.")
        return [TickerOutcome(ticker=t, outcome="SKIPPED_HALTED") for t in tickers]

    limits = load_limits()
    outcomes = [_run_one(t, run_id, mode, limits, order_notional, approve_fn) for t in tickers]

    if write_report_file:
        write_report(run_id, [o.to_report_entry() for o in outcomes], commit=commit_report)

    return outcomes


def _run_one(
    ticker: str, run_id: str, mode: str, limits: dict, order_notional: float,
    approve_fn: Callable[[str], bool] | None,
) -> TickerOutcome:
    if mode == "autonomous" and already_executed_today(run_id, ticker):
        return TickerOutcome(ticker=ticker, outcome="SKIPPED_DUPLICATE")

    try:
        # 1. Data (deterministic)
        df = fetch_daily_bars(ticker)
        data_age_min = (datetime.now(timezone.utc) - df.index[-1].to_pydatetime()).total_seconds() / 60
        log_agent_stage(run_id, ticker, "data", {"lookback_days": 400}, {"bars": len(df), "age_min": data_age_min})

        # 2. Signal (deterministic, two-signal: MA crossover filtered by RSI)
        sig = combined_signal(df)
        log_agent_stage(run_id, ticker, "signal", None, sig.to_dict())

        if sig.action == "HOLD":
            log_run(ticker, "HOLD", signal=sig.to_dict(), run_id=run_id)
            return TickerOutcome(ticker=ticker, outcome="HOLD", signal=sig.to_dict())

        # 3. Research (agent, advisory, non-fatal on failure)
        research = research_brief(ticker)
        log_agent_stage(run_id, ticker, "research", {"ticker": ticker}, research)

        # 4. Analyst (agent — explains + flags tension, cannot decide)
        rat = rationale(sig.to_dict(), df["close"].tolist(), research)
        log_agent_stage(run_id, ticker, "analyst", {"signal": sig.to_dict(), "research": research}, rat)

        # 5. Guardrails (deterministic — the real gate)
        snap = get_account_snapshot()
        gr = guardrail_check(
            action=sig.action, ticker=ticker, order_notional=order_notional,
            portfolio_equity=snap["equity"],
            current_position_notional=snap["positions"].get(ticker, 0.0),
            trades_today=_trades_today(run_id), data_age_minutes=data_age_min, limits=limits,
        )
        log_agent_stage(run_id, ticker, "guardrail", None, {"passed": gr.passed, "reasons": gr.reasons})

        if not gr.passed:
            log_run(ticker, "GUARDRAIL_BLOCKED", signal=sig.to_dict(), rationale=rat,
                    guardrail_passed=False, guardrail_reasons=gr.reasons, run_id=run_id)
            return TickerOutcome(ticker=ticker, outcome="GUARDRAIL_BLOCKED", signal=sig.to_dict(),
                                  research=research, rationale=rat,
                                  guardrail={"passed": False, "reasons": gr.reasons})

        # 6. Approval gate — mode-dependent
        if mode == "hitl":
            proposal_msg = f"PROPOSAL: {sig.action} ${order_notional:,.0f} of {ticker} (paper)"
            approved = (approve_fn or _default_approve)(proposal_msg)
            if not approved:
                log_run(ticker, "DECLINED", signal=sig.to_dict(), rationale=rat,
                        guardrail_passed=True, approved=False, run_id=run_id)
                return TickerOutcome(ticker=ticker, outcome="DECLINED", signal=sig.to_dict(),
                                      research=research, rationale=rat,
                                      guardrail={"passed": True, "reasons": []})
        else:  # autonomous
            verdict = guardian_mod.review({
                "ticker": ticker, "signal": sig.to_dict(), "rationale": rat, "research": research,
            })
            log_agent_stage(run_id, ticker, "guardian",
                             {"signal": sig.to_dict(), "rationale": rat, "research": research}, verdict)

            if verdict["verdict"] != guardian_mod.GuardianVerdict.PASS:
                log_run(ticker, "ESCALATED", signal=sig.to_dict(), rationale=rat,
                        guardrail_passed=True, guardrail_reasons=[verdict["reason"]], run_id=run_id)
                escalate(ticker, run_id, verdict["reason"])
                return TickerOutcome(ticker=ticker, outcome="ESCALATED", signal=sig.to_dict(),
                                      research=research, rationale=rat,
                                      guardrail={"passed": True, "reasons": []}, guardian=verdict)

        # 7. Execute (deterministic, gated on a passing GuardrailResult)
        order = place_order(ticker, sig.action, order_notional, gr)
        log_agent_stage(run_id, ticker, "execution", {"action": sig.action, "notional": order_notional}, order)
        log_run(ticker, "EXECUTED", signal=sig.to_dict(), rationale=rat, guardrail_passed=True,
                approved=True, order=order, run_id=run_id)
        return TickerOutcome(ticker=ticker, outcome="EXECUTED", signal=sig.to_dict(), research=research,
                              rationale=rat, guardrail={"passed": True, "reasons": []}, order=order)

    except (DataError, AnalystError, ExecutionError) as e:
        log_run(ticker, "ERROR", guardrail_passed=False, guardrail_reasons=[str(e)], run_id=run_id)
        return TickerOutcome(ticker=ticker, outcome="ERROR", error=str(e))
    except Exception as e:  # noqa: BLE001 — unknown errors also fail closed
        log_run(ticker, "ERROR", guardrail_reasons=[f"unexpected: {e}"], run_id=run_id)
        return TickerOutcome(ticker=ticker, outcome="ERROR", error=f"unexpected: {e}")


def _default_approve(proposal_msg: str) -> bool:
    print(f"\n{proposal_msg}")
    answer = input("Type 'approve' to execute, anything else to decline: ").strip().lower()
    return answer == "approve"


def _trades_today(run_id: str) -> int:
    import sqlite3
    from src.storage.db import DB_PATH
    if not DB_PATH.exists():
        return 0
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM runs WHERE outcome='EXECUTED' AND run_id=?", (run_id,)
        ).fetchone()
    return int(row[0])
