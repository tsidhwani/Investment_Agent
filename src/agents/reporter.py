"""Reporter agent. Writes the end-of-run markdown report and commits it to git.

Design choice vs. the original spec: the spec describes committing via the
GitHub REST API to a dedicated `reports` branch. This implementation commits
locally via the `git` CLI instead (same artifact, same "agent-driven git"
pattern) rather than shelling out to the GitHub API on every interactive run —
an unattended CI context (Phase 4's GitHub Actions job) is the appropriate
place for that to also `git push`, and the workflow does exactly that. See
docs/architecture.md for the full reasoning.

The report itself has no LLM step — it's a deterministic render of the run's
already-generated agent outputs. Nothing here needs to "write well"; it needs
to be a faithful, boring transcript.
"""
from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPORTS_DIR = Path("docs/reports")


class ReporterError(Exception):
    pass


def write_report(run_id: str, entries: list[dict], commit: bool = False) -> Path:
    """entries: one dict per ticker processed this run, each with whatever
    subset of {ticker, signal, research, rationale, guardrail, guardian,
    order, outcome} is available for that ticker.

    Writes docs/reports/<run_id>.md and, if `commit` is True, stages and
    commits just that file locally (never pushes — see module docstring).
    """
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORTS_DIR / f"{run_id}.md"
    path.write_text(_render(run_id, entries))

    if commit:
        _git_commit(path, run_id)

    return path


def _render(run_id: str, entries: list[dict]) -> str:
    lines = [
        f"# Daily Report — {run_id}",
        "",
        f"Generated {datetime.now(timezone.utc).isoformat()}",
        "",
    ]
    for e in entries:
        ticker = e.get("ticker", "?")
        outcome = e.get("outcome", "UNKNOWN")
        lines += [f"## {ticker} — {outcome}", ""]

        sig = e.get("signal")
        if sig:
            lines.append(f"**Signal:** `{sig}`")
        research = e.get("research")
        if research:
            lines.append(f"**Research:** {research.get('brief', '—')}")
            if research.get("risk_flags"):
                lines.append(f"**Risk flags:** {', '.join(research['risk_flags'])}")
        rat = e.get("rationale")
        if rat:
            lines.append(f"**Analyst:** {rat.get('summary', '—')}")
            if rat.get("tension"):
                lines.append(f"**Tension:** {rat['tension']}")
            if rat.get("anomalies"):
                lines.append(f"**Anomalies:** {', '.join(rat['anomalies'])}")
        guardrail = e.get("guardrail")
        if guardrail is not None:
            passed = guardrail.get("passed")
            lines.append(f"**Guardrail (deterministic):** {'PASS' if passed else 'BLOCK'}"
                          + (f" — {', '.join(guardrail.get('reasons', []))}" if not passed else ""))
        guardian = e.get("guardian")
        if guardian:
            lines.append(f"**Guardian:** {guardian.get('verdict')}"
                          + (f" — {guardian.get('reason')}" if guardian.get("reason") else ""))
        order = e.get("order")
        if order:
            lines.append(f"**Order:** {order}")
        lines.append("")
    return "\n".join(lines) + "\n"


def _git_commit(path: Path, run_id: str) -> None:
    try:
        subprocess.run(["git", "add", str(path)], check=True, capture_output=True)
        result = subprocess.run(
            ["git", "commit", "-m", f"Daily report {run_id}", "--", str(path)],
            capture_output=True, text=True,
        )
        # a "nothing to commit" result (identical report re-run same day) is not an error
        if result.returncode != 0 and "nothing to commit" not in result.stdout.lower():
            raise ReporterError(f"git commit failed: {result.stdout}\n{result.stderr}")
    except FileNotFoundError as e:
        raise ReporterError(f"git not available: {e}")
