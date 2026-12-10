"""Eval framework tests — runs golden cases as part of CI."""
import json
from pathlib import Path

import pytest

from src.fde.ai.eval.case import GoldenCase
from src.fde.ai.eval.runner import run_case
from src.fde.ai.eval.metrics import aggregate


GOLDEN_DIR = Path("golden_cases")


def test_golden_cases_loadable():
    """All golden cases parse as valid GoldenCase."""
    count = 0
    for f in GOLDEN_DIR.glob("*.json"):
        data = json.loads(f.read_text())
        items = data if isinstance(data, list) else [data]
        for item in items:
            GoldenCase(**item)
            count += 1
    assert count > 0, "No golden cases found"


@pytest.mark.parametrize("agent", ["guardian", "triage", "coa_drafter"])
def test_agent_accuracy(agent):
    """Deterministic agents must have 100% accuracy; LLM-tagged cases skipped in fast CI."""
    cases = []
    for f in GOLDEN_DIR.glob("*.json"):
        data = json.loads(f.read_text())
        items = data if isinstance(data, list) else [data]
        for item in items:
            case = GoldenCase(**item)
            if case.agent == agent and "llm" not in case.tags:
                cases.append(case)

    if not cases:
        pytest.skip(f"No golden cases for {agent}")

    results = [run_case(c) for c in cases]
    m = aggregate(results)

    # Deterministic agent should be 100%
    if agent == "guardian":
        assert m["accuracy"] == 1.0, (
            f"Guardian accuracy {m['accuracy']:.1%} < 100%: "
            f"failures = {[r.case_id for r in results if not r.passed]}"
        )
    else:
        # LLM agents: minimum 80%
        assert m["accuracy"] >= 0.80, f"{agent} accuracy {m['accuracy']:.1%} < 80%"


def test_metrics_aggregate():
    """Metrics aggregate correctly."""
    from src.fde.ai.eval.case import CaseResult
    results = [
        CaseResult(case_id="a", agent="guardian", passed=True, latency_ms=1.0),
        CaseResult(case_id="b", agent="guardian", passed=True, latency_ms=2.0),
        CaseResult(case_id="c", agent="guardian", passed=False, latency_ms=3.0, reason="test"),
    ]
    m = aggregate(results)
    assert m["total"] == 3
    assert m["passed"] == 2
    assert m["failed"] == 1
    assert m["accuracy"] == round(2 / 3, 3)
