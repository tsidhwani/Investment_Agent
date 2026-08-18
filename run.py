"""Phase 1 entry point: pull data -> deterministic signal -> analyst rationale
-> deterministic guardrails -> HUMAN APPROVAL -> paper order -> audit log.

Fail-closed philosophy: any exception anywhere results in NO ORDER and a
logged reason. 'Do nothing' is always the safe state.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

from dotenv import load_dotenv

load_dotenv()

from src.agents.analyst import AnalystError, rationale  # noqa: E402
from src.data.prices import DataError, fetch_daily_bars  # noqa: E402
from src.execution.guardrails import check, load_limits  # noqa: E402
from src.execution.orders import ExecutionError, get_account_snapshot, place_order  # noqa: E402
from src.storage.db import log_run  # noqa: E402
from src.strategy.ma_crossover import signal  # noqa: E402

TICKER = "SPY"
ORDER_NOTIONAL = 1000.0  # fixed $ size for Phase 1 simplicity


def main() -> int:
    limits = load_limits()
    try:
        # 1. Data (deterministic)
        df = fetch_daily_bars(TICKER)
        data_age_min = (
            datetime.now(timezone.utc) - df.index[-1].to_pydatetime()
        ).total_seconds() / 60

        # 2. Signal (deterministic)
        sig = signal(df)
        print(f"\nSignal for {TICKER}: {sig.to_dict()}")

        if sig.action == "HOLD":
            log_run(TICKER, "HOLD", signal=sig.to_dict())
            print("HOLD — nothing to do. Logged.")
            return 0

        # 3. Rationale (agent — explains, cannot decide)
        rat = rationale(sig.to_dict(), df["close"].tolist())
        print(f"\nAnalyst rationale:\n  {rat['summary']}\n  Caveats: {rat['confidence_notes']}")
        if rat["anomalies"]:
            print(f"  Anomalies flagged: {rat['anomalies']}")

        # 4. Guardrails (deterministic)
        snap = get_account_snapshot()
        result = check(
            action=sig.action, ticker=TICKER, order_notional=ORDER_NOTIONAL,
            portfolio_equity=snap["equity"],
            current_position_notional=snap["positions"].get(TICKER, 0.0),
            trades_today=_trades_today(), data_age_minutes=data_age_min, limits=limits,
        )
        if not result.passed:
            log_run(TICKER, "GUARDRAIL_BLOCKED", signal=sig.to_dict(), rationale=rat,
                    guardrail_passed=False, guardrail_reasons=result.reasons)
            print(f"\nGUARDRAIL BLOCKED: {result.reasons}")
            return 0

        # 5. Human approval (Phase 1-3 requirement)
        print(f"\nPROPOSAL: {sig.action} ${ORDER_NOTIONAL:,.0f} of {TICKER} (paper)")
        answer = input("Type 'approve' to execute, anything else to decline: ").strip().lower()
        if answer != "approve":
            log_run(TICKER, "DECLINED", signal=sig.to_dict(), rationale=rat,
                    guardrail_passed=True, approved=False)
            print("Declined. Logged, no order placed.")
            return 0

        # 6. Execute (deterministic, gated)
        order = place_order(TICKER, sig.action, ORDER_NOTIONAL, result)
        log_run(TICKER, "EXECUTED", signal=sig.to_dict(), rationale=rat,
                guardrail_passed=True, approved=True, order=order)
        print(f"\nOrder placed: {order}")
        return 0

    except (DataError, AnalystError, ExecutionError) as e:
        log_run(TICKER, "ERROR", guardrail_passed=False, guardrail_reasons=[str(e)])
        print(f"\nFAIL CLOSED — no order. Reason: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 — unknown errors also fail closed
        log_run(TICKER, "ERROR", guardrail_reasons=[f"unexpected: {e}"])
        print(f"\nFAIL CLOSED — unexpected error, no order: {e}", file=sys.stderr)
        return 1


def _trades_today() -> int:
    import json
    import sqlite3
    from src.storage.db import DB_PATH
    if not DB_PATH.exists():
        return 0
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM runs WHERE outcome='EXECUTED' AND date(ts)=date('now')"
        ).fetchone()
    return int(row[0])


if __name__ == "__main__":
    raise SystemExit(main())
