"""Entry point. Thin CLI over src/orchestrator.py.

Fail-closed philosophy: any exception anywhere results in NO ORDER and a
logged reason. 'Do nothing' is always the safe state.

Examples:
    python run.py                              # SPY, human-approval mode (default)
    python run.py --tickers SPY QQQ            # multiple tickers
    python run.py --mode autonomous            # Guardian-gated auto-execution (Phase 4)
"""
from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

load_dotenv()

from src.orchestrator import run  # noqa: E402

DEFAULT_TICKERS = ["SPY"]
ORDER_NOTIONAL = 1000.0  # fixed $ size for simplicity


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickers", nargs="+", default=DEFAULT_TICKERS)
    parser.add_argument("--mode", choices=["hitl", "autonomous"], default="hitl")
    parser.add_argument("--notional", type=float, default=ORDER_NOTIONAL)
    parser.add_argument("--commit-report", action="store_true",
                         help="git-commit the daily report file (used by the scheduled CI job)")
    args = parser.parse_args()

    outcomes = run(tickers=args.tickers, mode=args.mode, order_notional=args.notional,
                    commit_report=args.commit_report)

    had_error = False
    for o in outcomes:
        print(f"\n{o.ticker}: {o.outcome}")
        if o.signal:
            print(f"  signal: {o.signal}")
        if o.rationale:
            print(f"  analyst: {o.rationale.get('summary')}")
            if o.rationale.get("tension"):
                print(f"  tension: {o.rationale['tension']}")
        if o.guardian:
            print(f"  guardian: {o.guardian}")
        if o.guardrail and not o.guardrail.get("passed", True):
            print(f"  guardrail blocked: {o.guardrail.get('reasons')}")
        if o.order:
            print(f"  order: {o.order}")
        if o.error:
            print(f"  FAIL CLOSED — no order. Reason: {o.error}", file=sys.stderr)
            had_error = True

    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
