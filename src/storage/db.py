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
    ticker TEXT NOT NULL,
    signal_json TEXT,
    rationale_json TEXT,
    guardrail_passed INTEGER,
    guardrail_reasons TEXT,
    approved INTEGER,            -- human approval (Phase 1-3)
    order_json TEXT,             -- null if no order placed
    outcome TEXT NOT NULL        -- EXECUTED | DECLINED | GUARDRAIL_BLOCKED | ERROR | HOLD
);
"""


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(SCHEMA)
    return conn


def log_run(ticker: str, outcome: str, signal: dict | None = None,
            rationale: dict | None = None, guardrail_passed: bool | None = None,
            guardrail_reasons: list | None = None, approved: bool | None = None,
            order: dict | None = None) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO runs (ts, ticker, signal_json, rationale_json, guardrail_passed,"
            " guardrail_reasons, approved, order_json, outcome) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                datetime.now(timezone.utc).isoformat(), ticker,
                json.dumps(signal) if signal else None,
                json.dumps(rationale) if rationale else None,
                None if guardrail_passed is None else int(guardrail_passed),
                json.dumps(guardrail_reasons) if guardrail_reasons else None,
                None if approved is None else int(approved),
                json.dumps(order) if order else None,
                outcome,
            ),
        )
