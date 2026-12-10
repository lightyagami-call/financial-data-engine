"""Generic control totals — a sheet's own total rows must reconcile to its detail.

The reader used to detect 'Total ...' rows and then THROW THEM AWAY, so the
strongest free self-check in the file was never used, and the manifest always
shipped ``control_totals=[]``. This module reconciles every total row against a
contiguous block of detail rows above it (the usual shape of subtotals).

A total that matches NO block is reported ``passed=False`` — surfaced as a
warning, never hidden. (Derived totals like Gross Profit = Revenue - COGS do not
match a block-sum and are honestly reported as unmatched, not faked.)
"""
from __future__ import annotations

from typing import Optional

from src.fde.contract import ControlTotal

TOL = 0.005  # half a cent


def reconcile_totals(
    detail: list[tuple[int, Optional[float]]],
    totals: list[tuple[int, str, Optional[float]]],
) -> list[ControlTotal]:
    """detail=[(grid_idx, amount)] in sheet order; totals=[(grid_idx, label, amount)]."""
    out: list[ControlTotal] = []
    for t_idx, label, expected in totals:
        if expected is None:
            continue
        above = [(i, a) for i, a in detail if i < t_idx and a is not None]
        if not above:
            out.append(ControlTotal(name=label, expected=expected, actual=0.0, passed=False))
            continue
        amounts = [a for _, a in above]
        matched = None
        # contiguous blocks ending at the row just above the total (prefer longest => section total)
        n = len(amounts)
        run = 0.0
        sums = []
        for start in range(n - 1, -1, -1):
            run += amounts[start]
            sums.append(run)
        for s in reversed(sums):  # longest first
            if abs(s - expected) <= TOL:
                matched = s
                break
        if matched is None:
            matched = sum(amounts)   # report the full-sheet sum as 'actual' for the diff
        out.append(ControlTotal(name=label, expected=expected, actual=matched,
                                passed=abs(matched - expected) <= TOL))
    return out
