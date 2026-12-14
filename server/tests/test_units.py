import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from app import investigator  # noqa: E402
from app.detect import detect  # noqa: E402
from evaluate import score  # noqa: E402


def window(cpu=lambda t: 20, mem=lambda t: 40, seconds=900):
    return [{"t": float(t), "cpu_pct": cpu(t), "mem_pct": mem(t), "disk_pct": 50, "battery_pct": None,
             "on_ac": None} for t in range(0, seconds + 1, 5)]


def test_quiet_device_raises_nothing():
    assert detect(window()) == {}


def test_brief_spike_is_ignored():
    assert detect(window(cpu=lambda t: 99 if t > 870 else 20)) == {}


def test_sustained_cpu_and_leak_are_found():
    assert "cpu_saturation" in detect(window(cpu=lambda t: 98 if t > 700 else 20))
    assert "memory_leak" in detect(window(mem=lambda t: 40 + t / 60))


def test_detector_quality_does_not_regress():
    result = score(seeds=5)
    assert result["recall"] >= 0.95 and result["precision"] >= 0.95


class FakeEvidence:
    def get_process_changes(self):
        return [{"name": "leaky", "pid": 7, "avg_cpu_pct": 1, "mem_mb_first": 100, "mem_mb_last": 900}]


INCIDENT = {"kind": "memory_leak", "detail": "Memory rose"}


def test_agent_runs_tools_then_answers():
    answer = {"cause": "leaky", "evidence": ["900 MB"], "confidence": "high", "next_step": "restart"}
    replies = iter([
        {"role": "model", "parts": [{"functionCall": {"id": "1", "name": "get_process_changes"}}]},
        {"role": "model", "parts": [{"text": json.dumps(answer)}]},
    ])
    report = investigator.run_agent(INCIDENT, FakeEvidence(), lambda contents: next(replies))
    assert report["source"] == "llm" and report["tools_used"] == ["get_process_changes"]


def test_agent_rejects_an_answer_without_evidence():
    reply = {"role": "model", "parts": [{"text": "{}"}]}
    with pytest.raises(ValueError):
        investigator.run_agent(INCIDENT, FakeEvidence(), lambda contents: reply)


def test_rules_name_the_growing_process():
    assert "leaky" in investigator.rule_report(INCIDENT, FakeEvidence())["cause"]
