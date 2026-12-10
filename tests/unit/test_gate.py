"""Gate logic tests — doc §4.8."""

from src.fde.pipeline.gate import Gate, decide_gate


def test_zero_quarantine_pass():
    assert decide_gate(0, 100) == Gate.PASS


def test_small_quarantine_warn():
    assert decide_gate(5, 100, fail_ratio=0.10) == Gate.PASS_WITH_WARNINGS
    assert decide_gate(9, 100, fail_ratio=0.10) == Gate.PASS_WITH_WARNINGS


def test_at_threshold_fail():
    # exactly 10% -> FAIL (>= fail_ratio)
    assert decide_gate(10, 100, fail_ratio=0.10) == Gate.FAIL


def test_high_quarantine_fail():
    assert decide_gate(50, 100, fail_ratio=0.10) == Gate.FAIL


def test_empty_file_fail():
    assert decide_gate(0, 0) == Gate.FAIL


def test_custom_threshold():
    assert decide_gate(20, 100, fail_ratio=0.25) == Gate.PASS_WITH_WARNINGS
    assert decide_gate(25, 100, fail_ratio=0.25) == Gate.FAIL
