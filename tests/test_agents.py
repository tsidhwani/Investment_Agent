"""Unit tests for Research, Guardian, and Reporter. No live network calls —
LLM/API boundaries are monkeypatched, matching the existing Analyst test
pattern (test parsing/validation/fail-closed behavior, not the network).
"""
import json
from pathlib import Path

import pytest

from src.agents import guardian, research
from src.agents.guardian import GuardianError, GuardianVerdict
from src.agents.reporter import _render, write_report
from src.agents.research import ResearchError


# ---------------- research ----------------

def test_research_parse_valid():
    obj = research._parse('{"themes": ["a"], "risk_flags": [], "brief": "b"}')
    assert obj["themes"] == ["a"]


def test_research_parse_rejects_wrong_keys():
    with pytest.raises(ResearchError):
        research._parse('{"themes": [], "brief": "b"}')


def test_research_degraded_on_no_headlines(monkeypatch):
    monkeypatch.setattr(research, "_fetch_headlines", lambda ticker, limit=8: [])
    obj = research.brief("SPY")
    assert obj["risk_flags"] == ["RESEARCH_UNAVAILABLE: no recent headlines"]
    assert obj["themes"] == []


def test_research_degraded_on_fetch_failure(monkeypatch):
    def boom(ticker, limit=8):
        raise RuntimeError("network down")
    monkeypatch.setattr(research, "_fetch_headlines", boom)
    obj = research.brief("SPY")
    assert "RESEARCH_UNAVAILABLE" in obj["risk_flags"][0]
    assert "network down" in obj["risk_flags"][0]


def test_research_degraded_on_missing_api_key(monkeypatch):
    monkeypatch.setattr(research, "_fetch_headlines", lambda ticker, limit=8: ["headline"])
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    obj = research.brief("SPY")
    assert "ANTHROPIC_API_KEY" in obj["risk_flags"][0]


# ---------------- guardian ----------------

def test_guardian_parse_valid_pass():
    obj = guardian._parse('{"verdict": "PASS", "reason": ""}')
    assert obj["verdict"] == GuardianVerdict.PASS


def test_guardian_parse_valid_escalate():
    obj = guardian._parse('{"verdict": "ESCALATE", "reason": "manipulated-looking spike"}')
    assert obj["verdict"] == GuardianVerdict.ESCALATE


def test_guardian_parse_rejects_escalate_without_reason():
    with pytest.raises(GuardianError):
        guardian._parse('{"verdict": "ESCALATE", "reason": ""}')


def test_guardian_parse_rejects_invalid_verdict():
    with pytest.raises(GuardianError):
        guardian._parse('{"verdict": "MAYBE", "reason": ""}')


def test_guardian_fails_closed_to_escalate_when_no_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = guardian.review({"ticker": "SPY", "signal": {}, "rationale": {}, "research": {}})
    assert result["verdict"] == GuardianVerdict.ESCALATE


def test_guardian_fails_closed_on_llm_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key-for-test")

    class _BoomClient:
        def __init__(self, *a, **k):
            pass

        class messages:
            @staticmethod
            def create(*a, **k):
                raise RuntimeError("api down")

    monkeypatch.setattr(guardian.anthropic, "Anthropic", _BoomClient)
    result = guardian.review({"ticker": "SPY", "signal": {}, "rationale": {}, "research": {}})
    assert result["verdict"] == GuardianVerdict.ESCALATE
    assert "api down" in result["reason"]


# ---------------- reporter ----------------

def test_reporter_render_includes_all_sections():
    md = _render("2026-09-28", [{
        "ticker": "SPY", "outcome": "EXECUTED",
        "signal": {"action": "BUY"},
        "research": {"brief": "calm markets", "risk_flags": []},
        "rationale": {"summary": "golden cross", "tension": "none", "anomalies": []},
        "guardrail": {"passed": True, "reasons": []},
        "guardian": {"verdict": "PASS", "reason": ""},
        "order": {"order_id": "abc"},
    }])
    assert "SPY" in md and "EXECUTED" in md and "golden cross" in md and "PASS" in md


def test_reporter_render_handles_missing_fields():
    md = _render("2026-09-28", [{"ticker": "QQQ", "outcome": "HOLD"}])
    assert "QQQ" in md and "HOLD" in md


def test_write_report_creates_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    path = write_report("2026-09-28", [{"ticker": "SPY", "outcome": "HOLD"}], commit=False)
    assert path.exists()
    assert "SPY" in path.read_text()
