"""Revenue recognition schedule + deferred revenue.

Straight-line over the service term, in exact minor units: amount // n each month, the remainder goes to the
LAST month (so the schedule always sums to the invoice, to the cent). Recognition begins in the service-start
month. Credit notes reduce recognised revenue in the month they are issued (documented policy).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from src.fde.core.periods import month_end


def schedule(inv: dict) -> dict[date, int]:
    n = max(int(inv.get("months", 1) or 1), 1)
    start = inv.get("service_start") or inv["issue_date"]
    base, rem = divmod(inv["amount_minor"], n)
    out, y, m = {}, start.year, start.month
    for i in range(n):
        out[month_end(y, m)] = base + (rem if i == n - 1 else 0)
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def revenue_and_deferred(docs: list[dict], periods: list[date]) -> list[dict]:
    rec = defaultdict(int); billed = defaultdict(int); cn = defaultdict(int)
    for d in docs:
        pe = month_end(d["issue_date"].year, d["issue_date"].month)
        if d["doc_type"] == "invoice":
            billed[pe] += d["amount_minor"]
            for p, v in schedule(d).items():
                rec[p] += v
        else:
            cn[pe] += d["amount_minor"]
    out, cum_b, cum_r = [], 0, 0
    for p in periods:
        cum_b += billed[p]; cum_r += rec[p]
        out.append({"period": p, "billed_net": billed[p], "recognized": rec[p], "credit_notes_net": cn[p],
                    "recognized_after_credits": rec[p] - cn[p], "deferred_closing": cum_b - cum_r})
    return out


def recon_to_gl(periods, ar_rollfwd, rev_def, tax_by_period, tb, codes: dict) -> list[dict]:
    """Subledger vs GL. `tb` is the Phase-3 trial_balance frame (net = debit - credit)."""
    cum = {(r["period"], r["account_code"]): r["cum_net_minor"] for r in tb.iter_rows(named=True)}
    act = {(r["period"], r["account_code"]): r["net_minor"] for r in tb.iter_rows(named=True)}
    ar = {r["period"]: r["closing_ar"] for r in ar_rollfwd}
    de = {r["period"]: r for r in rev_def}
    out = []
    for p in periods:
        gl_ar = cum.get((p, codes["ar"]), 0)
        gl_def = -cum.get((p, codes["deferred"]), 0)
        gl_rev = -act.get((p, codes["revenue"]), 0)
        gl_tax = -act.get((p, codes["tax"]), 0)
        r = de[p]
        rows = [("ar", ar[p], gl_ar), ("deferred_revenue", r["deferred_closing"], gl_def),
                ("revenue", r["recognized_after_credits"], gl_rev), ("sales_tax", tax_by_period.get(p, 0), gl_tax)]
        for name, sub, gl in rows:
            out.append({"period": p, "item": name, "subledger_minor": sub, "gl_minor": gl, "diff_minor": sub - gl,
                        "ties": sub == gl})
    return out
