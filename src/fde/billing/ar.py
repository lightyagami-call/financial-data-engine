"""AR engine: outstanding per invoice, aging, rollforward, DSO — all integer minor units.

Invariants (checked, not assumed):
  rollforward:  opening + invoiced(net+tax) - credit_notes - payments == closing     (every month)
  closing(t) == sum of per-invoice outstanding recomputed independently as of t
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from src.fde.core.periods import month_end
from src.fde.saas.mrr import months_between

BUCKETS = ["not_due", "1-30", "31-60", "61-90", "90+"]


def bucket(days_past_due: int) -> str:
    if days_past_due <= 0:
        return "not_due"
    if days_past_due <= 30:
        return "1-30"
    if days_past_due <= 60:
        return "31-60"
    if days_past_due <= 90:
        return "61-90"
    return "90+"


def total_minor(d: dict) -> int:
    return d["amount_minor"] + d["tax_minor"]


def outstanding(docs: list[dict], payments: list[dict], as_of: date) -> dict[str, int]:
    """invoice_id -> outstanding as of date. Credit notes reduce their referenced invoice."""
    out = {d["invoice_id"]: total_minor(d) for d in docs if d["doc_type"] == "invoice" and d["issue_date"] <= as_of}
    for d in docs:
        if d["doc_type"] == "credit_note" and d["issue_date"] <= as_of and d.get("ref_invoice") in out:
            out[d["ref_invoice"]] -= total_minor(d)
    for p in payments:
        if p["date"] <= as_of and p["invoice_id"] in out:
            out[p["invoice_id"]] -= p["amount_minor"]
    return out


def aging(docs, payments, as_of: date) -> list[dict]:
    out = outstanding(docs, payments, as_of)
    inv = {d["invoice_id"]: d for d in docs if d["doc_type"] == "invoice"}
    agg = defaultdict(lambda: {"amount_minor": 0, "count": 0})
    for iid, bal in out.items():
        if bal == 0:
            continue
        b = bucket((as_of - inv[iid]["due_date"]).days)
        k = (inv[iid]["customer_key"], b)
        agg[k]["amount_minor"] += bal; agg[k]["count"] += 1
    return [{"as_of": as_of, "customer_key": c, "bucket": b, **v} for (c, b), v in sorted(agg.items())]


def rollforward(docs, payments, periods: list[date]) -> list[dict]:
    rows, prev = [], 0
    for p in periods:
        lo = date(p.year, p.month, 1)
        inv = sum(total_minor(d) for d in docs if d["doc_type"] == "invoice" and lo <= d["issue_date"] <= p)
        cn = sum(total_minor(d) for d in docs if d["doc_type"] == "credit_note" and lo <= d["issue_date"] <= p)
        pay = sum(x["amount_minor"] for x in payments if lo <= x["date"] <= p)
        closing = prev + inv - cn - pay
        direct = sum(outstanding(docs, payments, p).values())          # independent recomputation
        rows.append({"period": p, "opening_ar": prev, "invoiced": inv, "credit_notes": cn, "payments": pay,
                     "closing_ar": closing, "closing_ar_recomputed": direct, "closes": closing == direct})
        prev = closing
    return rows


def dso(rollfwd: list[dict], window: int = 3) -> list[dict]:
    out = []
    for i, r in enumerate(rollfwd):
        w = rollfwd[max(0, i - window + 1): i + 1]
        billed = sum(x["invoiced"] - x["credit_notes"] for x in w)
        days = 30 * len(w)
        out.append({"period": r["period"], "dso": round(r["closing_ar"] / billed * days, 1) if billed > 0 else None})
    return out
