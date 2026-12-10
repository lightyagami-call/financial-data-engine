"""MRR engine: subscriptions/billing -> monthly MRR panel -> movements -> waterfall -> KPIs -> revenue recon.

Conventions (documented, enforced):
  * MRR is a MONTH-END SNAPSHOT: a subscription counts in month M iff start <= month_end(M) < end.
  * annual = amount/12, quarterly = amount/3, rounded HALF_UP to minor units (rounding noted, not hidden).
  * movement per customer-month: new | reactivation | expansion | contraction | churn | flat
  * the waterfall must close EXACTLY in minor units: opening + new + reactivation + expansion
    - contraction - churn == closing, and opening(t+1) == closing(t).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from src.fde.core.periods import month_end

INTERVAL_MONTHS = {"month": 1, "monthly": 1, "mo": 1, "m": 1, "quarter": 3, "quarterly": 3, "q": 3,
                   "year": 12, "yearly": 12, "annual": 12, "annually": 12, "y": 12, "yr": 12,
                   "semiannual": 6, "half-year": 6, "biannual": 6}


def months_between(start: date, end: date) -> list[date]:
    out, y, m = [], start.year, start.month
    while date(y, m, 1) <= end.replace(day=1):
        out.append(month_end(y, m))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def monthly_amount(price_minor: int, interval: str) -> int:
    n = INTERVAL_MONTHS.get(str(interval).strip().lower())
    if n is None:
        raise ValueError(f"unknown billing interval {interval!r}")
    return int((Decimal(price_minor) / Decimal(n)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def expand_subscription(price_minor: int, interval: str, start: date, end: Optional[date],
                        horizon: date) -> dict[date, int]:
    """{month_end: mrr_minor} for every month-end the subscription is active."""
    mrr = monthly_amount(price_minor, interval)
    out = {}
    for me in months_between(start, horizon):
        if start <= me and (end is None or me < end):
            out[me] = mrr
    return out


def movements(panel: dict[str, dict[date, int]], periods: list[date]) -> list[dict]:
    """panel[customer][period] -> mrr. Returns one row per customer-period with a movement."""
    rows = []
    for cust, series in panel.items():
        ever = False
        prev = 0
        for p in periods:
            cur = series.get(p, 0)
            if prev == 0 and cur > 0:
                mv = "reactivation" if ever else "new"
            elif prev > 0 and cur == 0:
                mv = "churn"
            elif prev > 0 and cur > prev:
                mv = "expansion"
            elif prev > 0 and 0 < cur < prev:  # nomutate: prev>0 vs prev>1 is equivalent here — no integer lies strictly between 0 and 1
                mv = "contraction"
            elif prev > 0 and cur == prev:
                mv = "flat"
            else:
                prev = cur
                continue                     # inactive and stays inactive: no row
            rows.append({"customer_key": cust, "period": p, "mrr_minor": cur, "prev_mrr_minor": prev,
                         "delta_minor": cur - prev, "movement": mv})
            if cur > 0:
                ever = True
            prev = cur
    return rows


def waterfall(mv_rows: list[dict], periods: list[date]) -> list[dict]:
    by_p: dict[date, dict] = {p: defaultdict(int) for p in periods}
    for r in mv_rows:
        w = by_p[r["period"]]
        k = r["movement"]
        if k != "flat":
            w[k] += abs(r["delta_minor"])
        w["n_" + k] += 1
    out, closing_prev, active_prev = [], 0, 0
    for p in periods:
        w = by_p[p]
        opening = closing_prev
        closing = opening + w["new"] + w["reactivation"] + w["expansion"] - w["contraction"] - w["churn"]
        n_open = active_prev
        n_close = n_open + w["n_new"] + w["n_reactivation"] - w["n_churn"]
        out.append({"period": p, "opening_mrr": opening, "new": w["new"], "reactivation": w["reactivation"],
                    "expansion": w["expansion"], "contraction": w["contraction"], "churn": w["churn"],
                    "closing_mrr": closing, "opening_customers": n_open, "new_customers": w["n_new"],
                    "reactivated_customers": w["n_reactivation"], "churned_customers": w["n_churn"],
                    "closing_customers": n_close})
        closing_prev, active_prev = closing, n_close
    return out


def verify_waterfall(wf: list[dict], panel: dict[str, dict[date, int]]) -> dict:
    """closing(t) must equal the sum of the panel at t (independent recomputation), and chain."""
    bad = []
    prev_close = 0
    for w in wf:
        direct = sum(s.get(w["period"], 0) for s in panel.values())
        direct_n = sum(1 for s in panel.values() if s.get(w["period"], 0) > 0)
        if w["closing_mrr"] != direct or w["closing_customers"] != direct_n or w["opening_mrr"] != prev_close:
            bad.append(str(w["period"]))
        prev_close = w["closing_mrr"]
    return {"closes": not bad, "bad_periods": bad}


def kpis(wf: list[dict]) -> list[dict]:
    out = []
    for w in wf:
        o = w["opening_mrr"]
        def r(x, n=4):
            return None if x is None else round(x, n)
        nrr = (o + w["expansion"] - w["contraction"] - w["churn"]) / o if o else None
        grr = (o - w["contraction"] - w["churn"]) / o if o else None
        lost = w["contraction"] + w["churn"]
        quick = (w["new"] + w["reactivation"] + w["expansion"]) / lost if lost else None
        out.append({"period": w["period"], "mrr": w["closing_mrr"], "arr": w["closing_mrr"] * 12,
                    "customers": w["closing_customers"],
                    "arpa": r(w["closing_mrr"] / w["closing_customers"], 2) if w["closing_customers"] else None,
                    "nrr": r(nrr), "grr": r(grr),
                    "logo_churn": r(w["churned_customers"] / w["opening_customers"]) if w["opening_customers"] else None,
                    "quick_ratio": r(quick, 2)})
    return out


def recon_mrr_revenue(mrr_by_period: dict[date, int], revenue_by_period: dict[date, int],
                      adjustments_by_period: Optional[dict[date, int]] = None, tolerance_pct: float = 0.02) -> list[dict]:
    """Subscription revenue (GL) should equal MRR minus explained reductions (credit notes). Anything left is
    UNEXPLAINED and flagged past tolerance — never absorbed."""
    adjustments_by_period = adjustments_by_period or {}
    out = []
    for p in sorted(set(mrr_by_period) | set(revenue_by_period)):
        mrr, rev, adj = mrr_by_period.get(p, 0), revenue_by_period.get(p, 0), adjustments_by_period.get(p, 0)
        expected = mrr - adj
        diff = rev - expected
        base = max(abs(expected), 1)
        out.append({"period": p, "mrr": mrr, "gl_revenue": rev, "explained_adjustments": adj,
                    "unexplained_minor": diff, "unexplained_pct": round(abs(diff) / base, 6),
                    "within_tolerance": abs(diff) / base <= tolerance_pct})
    return out
