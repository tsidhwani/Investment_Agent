"""SQLite audit trail. Every run writes here, trade or no trade."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("data.sqlite")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    run_id TEXT,                 -- YYYY-MM-DD, one per calendar day (idempotency key)
    ticker TEXT NOT NULL,
    signal_json TEXT,
    rationale_json TEXT,
    guardrail_passed INTEGER,
    guardrail_reasons TEXT,
    approved INTEGER,            -- human approval (Phase 1-3), or Guardian PASS (Phase 4)
    order_json TEXT,             -- null if no order placed
    outcome TEXT NOT NULL        -- EXECUTED | DECLINED | GUARDRAIL_BLOCKED | ESCALATED | ERROR | HOLD | SKIPPED_HALTED | SKIPPED_DUPLICATE
);

CREATE TABLE IF NOT EXISTS agent_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    stage TEXT NOT NULL,         -- data | signal | research | analyst | guardrail | guardian | execution | report
    input_json TEXT,
    output_json TEXT
);
"""


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive, idempotent schema migrations for DBs created before `run_id`
    existed on `runs`. Safe to run on every connection.
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
    if "run_id" not in cols:
        conn.execute("ALTER TABLE runs ADD COLUMN run_id TEXT")


def log_run(ticker: str, outcome: str, signal: dict | None = None,
            rationale: dict | None = None, guardrail_passed: bool | None = None,
            guardrail_reasons: list | None = None, approved: bool | None = None,
            order: dict | None = None, run_id: str | None = None) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO runs (ts, run_id, ticker, signal_json, rationale_json, guardrail_passed,"
            " guardrail_reasons, approved, order_json, outcome) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                datetime.now(timezone.utc).isoformat(),
                run_id or datetime.now(timezone.utc).date().isoformat(),
                ticker,
                json.dumps(signal) if signal else None,
                json.dumps(rationale) if rationale else None,
                None if guardrail_passed is None else int(guardrail_passed),
                json.dumps(guardrail_reasons) if guardrail_reasons else None,
                None if approved is None else int(approved),
                json.dumps(order) if order else None,
                outcome,
            ),
        )


def log_agent_stage(run_id: str, ticker: str, stage: str, input_data: dict | None,
                     output_data: dict | None) -> None:
    """Every pipeline stage writes its input/output here so any day's run can be
    replayed and inspected stage-by-stage, independent of the summary `runs` row.
    """
    with _conn() as conn:
        conn.execute(
            "INSERT INTO agent_logs (ts, run_id, ticker, stage, input_json, output_json)"
            " VALUES (?,?,?,?,?,?)",
            (
                datetime.now(timezone.utc).isoformat(), run_id, ticker, stage,
                json.dumps(input_data, default=str) if input_data is not None else None,
                json.dumps(output_data, default=str) if output_data is not None else None,
            ),
        )


def already_executed_today(run_id: str, ticker: str) -> bool:
    """Idempotency check for autonomous mode: has this (run_id, ticker) already
    reached a terminal outcome today? A second scheduled trigger the same day
    must no-op rather than re-evaluate and potentially double-trade.
    """
    with _conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM runs WHERE run_id=? AND ticker=?"
            " AND outcome IN ('EXECUTED','DECLINED','GUARDRAIL_BLOCKED','ESCALATED','HOLD')",
            (run_id, ticker),
        ).fetchone()
    return bool(row[0])
