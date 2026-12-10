"""Plan-vs-actual variance. Convention (single, documented):

    both sides natural-positive;  variance = actual - plan
    favorable:  revenue -> variance >= 0 ;  expense -> variance <= 0 ;  other -> n/a
Missing sides are NEVER silently zero-filled: the row carries plan_missing / actual_missing flags.
Future periods (beyond the last closed actual) are plan-only and excluded from variance totals.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Optional


def compute_variance(plan: list[dict], actual: list[dict], classes: dict[str, str], as_of: date,
                     materiality_pct: float = 0.10, materiality_abs_minor: int = 100_00) -> list[dict]:
    """plan=[{scenario,period,account_code,amount_minor}], actual=[{period,account_code,amount_minor}]"""
    act = defaultdict(int); act_keys = set()
    for a in actual:
        k = (a["period"], a["account_code"]); act[k] += a["amount_minor"]; act_keys.add(k)
    pl_ = defaultdict(int); pl_keys = set(); scen = sorted({p["scenario"] for p in plan})
    for p in plan:
        k = (p["scenario"], p["period"], p["account_code"]); pl_[k] += p["amount_minor"]; pl_keys.add(k)
    out = []
    keys = {(s, per, acc) for (s, per, acc) in pl_keys}
    for s in scen:                                   # unbudgeted actuals appear under every scenario
        keys |= {(s, per, acc) for (per, acc) in act_keys}
    for s, per, acc in sorted(keys):
        pm = (s, per, acc) not in pl_keys
        am = (per, acc) not in act_keys
        plan_v, act_v = pl_.get((s, per, acc), 0), act.get((per, acc), 0)
        closed = per <= as_of
        var = act_v - plan_v if closed else None
        cls = classes.get(acc, "other")
        fav = None
        if closed and cls == "revenue":
            fav = var >= 0
        elif closed and cls == "expense":
            fav = var <= 0
        pct = (var / abs(plan_v)) if (closed and plan_v) else None
        material = None
        if closed:
            material = abs(var) >= materiality_abs_minor and (pct is None or abs(pct) >= materiality_pct)
        out.append({"scenario": s, "period": per, "account_code": acc, "account_class": cls,
                    "plan_minor": plan_v, "actual_minor": act_v if closed else None, "variance_minor": var,
                    "variance_pct": None if pct is None else round(pct, 6), "favorable": fav, "material": material,
                    "status": "closed" if closed else "future", "plan_missing": pm and closed,
                    "actual_missing": am and closed})
    return out


def summarize(rows: list[dict]) -> list[dict]:
    """Per scenario x period: revenue / expense / net-income variance (favorable-positive for net)."""
    agg = defaultdict(lambda: defaultdict(int))
    for r in rows:
        if r["status"] != "closed" or r["account_class"] not in ("revenue", "expense"):
            continue
        k = (r["scenario"], r["period"]); c = r["account_class"]
        agg[k][c + "_plan"] += r["plan_minor"]; agg[k][c + "_actual"] += r["actual_minor"]
    out = []
    for (s, p), v in sorted(agg.items()):
        ni_plan = v["revenue_plan"] - v["expense_plan"]; ni_act = v["revenue_actual"] - v["expense_actual"]
        out.append({"scenario": s, "period": p, "revenue_plan": v["revenue_plan"], "revenue_actual": v["revenue_actual"],
                    "expense_plan": v["expense_plan"], "expense_actual": v["expense_actual"],
                    "net_income_plan": ni_plan, "net_income_actual": ni_act, "net_income_variance": ni_act - ni_plan})
    return out
