"""Operational primitives that aren't part of the trading pipeline itself:
the kill switch and the escalation notifier. Deterministic, no LLM imports.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

HALT_PATH = Path("HALT")


def is_halted() -> bool:
    """Kill switch. If a file named HALT exists at the repo root, the
    orchestrator must not fetch data, call any agent, or place any order —
    checked first, before anything else. Removing the file resumes normal
    operation. You can halt the system from your phone by committing one file.
    """
    return HALT_PATH.exists()


def escalate(ticker: str, run_id: str, reason: str) -> None:
    """Notify a human of an ESCALATE verdict. In CI (GitHub Actions, where
    GITHUB_TOKEN and the `gh` CLI are available) this opens a GitHub Issue.
    Locally, it just prints — there's no inbox to open on a laptop.
    """
    title = f"[ESCALATION] {ticker} — {run_id}"
    body = f"Guardian escalated this proposal and it was NOT executed.\n\nReason: {reason}"

    if os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GITHUB_TOKEN"):
        try:
            subprocess.run(
                ["gh", "issue", "create", "--title", title, "--body", body, "--label", "escalation"],
                check=True, capture_output=True, text=True,
            )
            return
        except Exception as e:  # noqa: BLE001 — escalation delivery failure must not crash the run
            print(f"[escalate] failed to open GitHub issue, falling back to stdout: {e}")

    print(f"\n*** {title} ***\n{body}\n")
