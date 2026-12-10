from dataclasses import dataclass
from enum import Enum
from typing import Optional
from src.fde.validation.golden_sample import GoldenSamplePlan


class FailureCategory(str, Enum):
    DATA = "data"
    MAPPING = "mapping"
    ENGINE = "engine"
    UNKNOWN = "unknown"


@dataclass
class TriageEntry:
    source_row: int
    engine_value: float
    verified_value: Optional[float]
    category: FailureCategory
    suggested_fix: str
    notes: str = ""


def triage_failures(plan):
    fails = [c for c in plan.cells if c.status == "mismatch"]
    if not fails: return []
    entries = []
    for c in fails:
        ev, vv = c.engine_value, c.verified_value
        if vv is None:
            cat, sug = FailureCategory.DATA, "Verified missing"
        elif ev == 0 and vv != 0:
            cat, sug = FailureCategory.DATA, "Engine 0; source has value"
        elif vv == 0 and ev != 0:
            cat, sug = FailureCategory.DATA, "Source 0; engine computed"
        elif (ev < 0) != (vv < 0):
            cat, sug = FailureCategory.DATA, "Sign flip"
        elif abs(ev - vv) / max(abs(vv), 1) < 0.001:
            cat, sug = FailureCategory.ENGINE, "Float rounding"
        elif abs(ev / max(abs(vv), 1) - 1000) < 1:
            cat, sug = FailureCategory.DATA, "Factor 1000 (thousands)"
        elif abs(ev / max(abs(vv), 1) - 100) < 1:
            cat, sug = FailureCategory.DATA, "Factor 100 (lakhs)"
        elif c.account_code is None:
            cat, sug = FailureCategory.MAPPING, "Account missing"
        else:
            cat, sug = FailureCategory.UNKNOWN, "Needs review"
        entries.append(TriageEntry(c.source_row, ev, vv, cat, sug))
    return entries


def summary_by_category(entries):
    from collections import Counter
    return dict(Counter(e.category.value for e in entries))
