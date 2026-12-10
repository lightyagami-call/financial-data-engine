"""FP&A budget-line validator. Canonical GL strings are the ONLY accepted ones: a variant like '6200 - AWS Cloud' looks mappable
but is a guess (sandbox: its true account was 4000), so it is quarantined for approval, never auto-mapped."""
from __future__ import annotations

from decimal import Decimal

from src.fde.core.money import MoneyError
from src.fde.core.periods import PeriodError
from src.fde.tables.core import RowResult, money, month_grain, close, keeper_index

CANON_GL = {"4000-Subscription Revenue", "5000-Hosting & COGS", "6100-Salaries & Payroll",
            "6200-Cloud Infrastructure", "6300-Performance Marketing", "6400-Enterprise SaaS Tools"}


def validate_fpna(rows: list[dict]) -> list[RowResult]:
    from collections import defaultdict
    out, ids = [], set()
    gkeys = []
    for raw in rows:                                           # pre-pass: grain key per row, so the keeper is order-independent
        try:
            gm = month_grain(raw["fiscal_month"])
        except PeriodError:
            gm = None
        gkeys.append(None if gm is None else (gm, raw["department"], raw["cost_center"], raw["gl_account"], raw["currency"]))
    by_grain = defaultdict(list)
    for i, g in enumerate(gkeys):
        if g is not None:
            by_grain[g].append(i)
    canon_id = lambda s: s == s.strip().upper() and not s.upper().endswith("-DUP")
    keep_grain = {g: next((i for i in ix if canon_id(rows[i]["budget_line_id"])), ix[0]) for g, ix in by_grain.items()}
    keep = keeper_index([r["budget_line_id"] for r in rows], lambda s: s.strip().upper().removesuffix("-DUP"))
    for i, raw in enumerate(rows):
        r = RowResult(i, raw)
        lid = raw["budget_line_id"].strip().upper().removesuffix("-DUP")
        try:
            m = month_grain(raw["fiscal_month"]); r.out["fiscal_month"] = m.isoformat()
            if raw["fiscal_month"].strip() != m.isoformat():
                r.repair("fiscal_month", raw["fiscal_month"], m.isoformat(), "month-grain", "mixed_date_fmt")
        except PeriodError:
            r.q("invalid_fiscal_month"); m = None
        gl = raw["gl_account"]
        if gl not in CANON_GL:
            r.q("unmapped_coa_gl")
        if keep[lid] != i or (gkeys[i] is not None and keep_grain[gkeys[i]] != i):
            r.q("duplicate_grain_key"); out.append(r.finish()); continue
        ids.add(lid)
        try:
            b_raw, a_raw, v_raw = raw["budget_amount"], raw["actual_amount"], raw["variance_reported"]
            try: b = money(b_raw)
            except MoneyError: b = None
            try: a = money(a_raw)
            except MoneyError: a = None
            try: v = money(v_raw)
            except MoneyError: v = None
            plausible = lambda x: x is not None and (b is None or a is None or abs(x) <= max(abs(b), abs(a)) + Decimal("0.01"))
            if b is None and a is not None and v is not None and a >= 0 and abs(v) <= a:          # single unknown: budget = actual - variance
                r.repair("budget_amount", b_raw, a - v, "identity(actual-variance)", "nan_budget_amount"); b = a - v
            elif b is None:
                r.q("nan_budget_amount")
            if a is None and b is not None and v is not None and abs(v) <= b + abs(v) and v != Decimal("999999.99"):
                r.repair("actual_amount", a_raw, b + v, "identity(budget+variance)", "dirty_currency_str"); a = b + v
            elif a is None:
                r.q("dirty_currency_str")
            elif a_raw not in (f"{a}", f"{float(a)}") and a >= 0:
                r.repair("actual_amount", a_raw, a, "parse", "dirty_currency_str")
            if a is not None and b is not None and v is not None:
                if a < 0:                                                      # sign: confirm by the variance identity, else quarantine
                    if close(b + v, -a):
                        r.repair("actual_amount", a_raw, -a, "sign-flip(variance identity)", "expense_sign_reversal"); a = -a
                    else:
                        r.q("expense_sign_reversal")
                if a >= 0 and not close(a - b, v):
                    if not plausible(v):
                        r.repair("variance_reported", v_raw, a - b, "recompute(derived)", "variance_formula_break")
                    else:
                        r.q("variance_formula_break")
            if r.quarantine is None:
                r.out.setdefault("actual_amount", a); r.out.setdefault("budget_amount", b)
        except MoneyError:
            r.q("dirty_currency_str")
        out.append(r.finish())
    return out
