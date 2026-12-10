"""Xero 'Budget Variance' report reader.

Real finding: the Xero Demo Company has NO budget — every 'Overall Budget' cell is 0 — so the report is only an
(independent) statement of ACTUALS by account. This reader reports `budget_defined=False` instead of pretending a plan exists,
and exposes the actuals so they can be cross-checked against the GL-derived P&L."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from src.fde.core.money import to_minor


def looks_like_budget_variance(path) -> bool:
    try:
        for r in load_workbook(path, data_only=True).active.iter_rows(min_row=1, max_row=12, values_only=True):
            if any(isinstance(c, str) and "overall budget" in c.lower() for c in r):
                return True
    except Exception:
        return False
    return False


def read_budget_variance(path) -> dict:
    ws = load_workbook(path, data_only=True).active
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    hi = next((i for i, r in enumerate(rows[:15]) if str(r[0] or "").strip().lower() == "account"), None)
    if hi is None:
        raise ValueError("not a Xero Budget Variance report: no 'Account' header")
    hdr = rows[hi]
    periods = {}
    for j, h in enumerate(hdr):
        t = str(h or "")
        if j == 0 or not t or t.lower().startswith(("variance",)):
            continue
        base = t.replace(" Overall Budget", "").strip()
        periods.setdefault(base, {})["budget" if "budget" in t.lower() else "actual"] = j
    if not periods or any("actual" not in p for p in periods.values()):
        raise ValueError("Budget Variance: could not pair actual/budget columns")
    accounts = {}
    for r in rows[hi + 1:]:
        name = r[0]
        if not name or str(name).startswith(("Total", "Net ", "Gross ")):
            continue
        if not any(isinstance(r[p["actual"]], (int, float)) for p in periods.values()):
            continue                                                   # section heading
        accounts[str(name).strip()] = {pl: {"actual_minor": to_minor(Decimal(str(r[p["actual"]] or 0))),
                                            "budget_minor": to_minor(Decimal(str(r[p.get("budget", 0)] or 0))) if "budget" in p else 0}
                                       for pl, p in periods.items()}
    defined = any(v["budget_minor"] != 0 for a in accounts.values() for v in a.values())
    return {"periods": list(periods), "accounts": accounts, "budget_defined": defined}
