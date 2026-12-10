"""
Gate logic — doc §4.8.
PASS / PASS_WITH_WARNINGS / FAIL — downstream blocked on FAIL.
"""

from enum import Enum


class Gate(str, Enum):
    PASS = "PASS"
    PASS_WITH_WARNINGS = "PASS_WITH_WARNINGS"
    FAIL = "FAIL"


def decide_gate(
    quarantined: int,
    total: int,
    fail_ratio: float = 0.10,
) -> Gate:
    """
    - 0 quarantined           -> PASS
    - ratio < fail_ratio      -> PASS_WITH_WARNINGS
    - ratio >= fail_ratio     -> FAIL
    - total == 0              -> FAIL (empty file)
    """
    if total == 0:
        return Gate.FAIL
    if quarantined == 0:
        return Gate.PASS
    if quarantined / total < fail_ratio:
        return Gate.PASS_WITH_WARNINGS
    return Gate.FAIL
