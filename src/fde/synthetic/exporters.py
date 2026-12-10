"""Export a synthetic world in the *shapes real systems produce* — including the mess.

Styles:  quickbooks (title rows, Num/Name/Memo, continuation lines, 'TOTAL' row, text money, MM/DD/YYYY)
         xero       (signed Net Amount, '05 Jan 2025' dates, account code + name)
         odoo       (Journal Entry / Label, real Excel date cells, codes)
Defects (optional, with truth): unbalanced entry, unknown account, garbage date, duplicate import.
"""
from __future__ import annotations

import copy
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _names(coa):
    return {e.account_code: (e.aliases[0] if e.aliases else e.account_name) for e in coa}


def _fmt(minor: int, as_text: bool) -> object:
    if minor == 0:
        return None
    v = minor / 100
    return f"{v:,.2f}" if as_text else round(v, 2)


def export_gl(world, path, style: str, coa, defects: bool = False, seed_pick: int = 3) -> dict:
    entries = copy.deepcopy(world.entries)
    truth = {"unbalanced": [], "unresolved": [], "bad_date_rows": 0, "duplicates": 0}
    extra_lines = []
    if defects:
        e = entries[seed_pick * 7]
        e["lines"][0] = (e["lines"][0][0], e["lines"][0][1] + 100, e["lines"][0][2])   # +$1.00 -> unbalanced
        truth["unbalanced"].append(e["entry_id"])
        e2 = entries[seed_pick * 11]
        e2["lines"].append(("MYSTERY ACCOUNT", 0, 0))
        e2["lines"][-1] = ("MYSTERY ACCOUNT", 500, 0); e2["lines"].append((e2["lines"][0][0], 0, 500))
        truth["unresolved"].append(e2["entry_id"])
        dup = copy.deepcopy(entries[seed_pick * 13]); dup["entry_id"] += "-DUP"
        entries.append(dup); truth["duplicates"] = 1
    names = _names(coa)
    wb = Workbook(); ws = wb.active; ws.title = "Journal"
    td = tc = 0
    if style == "quickbooks":
        ws.append([f"{world.entity.replace('_', ' ').title()}"]); ws.append(["Journal"]); ws.append(["January - December 2025"]); ws.append([])
        ws.append(["Date", "Transaction Type", "Num", "Name", "Memo/Description", "Account", "Debit", "Credit"])
        for k, e in enumerate(entries):
            for j, (acct, dr, cr) in enumerate(e["lines"]):
                lab = names.get(acct, acct)
                d = e["date"].strftime("%m/%d/%Y") if j == 0 else None
                ws.append([d, e["type"] if j == 0 else None, e["entry_id"] if j == 0 else None, None,
                           e["memo"] if j == 0 else None, lab, _fmt(dr, k % 2 == 0), _fmt(cr, k % 2 == 0)])
                td += dr; tc += cr
            if k % 40 == 39:
                ws.append([])
        ws.append(["TOTAL", None, None, None, None, None, td / 100, tc / 100])
    elif style == "xero":
        ws.append(["Journal Report"]); ws.append([]); ws.append(["Journal #", "Date", "Account Code", "Account", "Description", "Net Amount"])
        for e in entries:
            for acct, dr, cr in e["lines"]:
                ws.append([e["entry_id"], f'{e["date"].day:02d} {MON[e["date"].month-1]} {e["date"].year}', acct,
                           names.get(acct, acct), e["memo"], round((dr - cr) / 100, 2)])
    elif style == "odoo":
        ws.append(["Journal Entry", "Date", "Account", "Label", "Debit", "Credit"])
        for e in entries:
            for acct, dr, cr in e["lines"]:
                ws.append([e["entry_id"], datetime(e["date"].year, e["date"].month, e["date"].day), acct, e["memo"],
                           round(dr / 100, 2), round(cr / 100, 2)])
    else:
        raise ValueError(style)
    if defects:
        ws.append([]); 
        if style == "quickbooks":
            ws.append(["31/02/2025", "Journal", "JE-BADDATE", None, "garbage", names["1000"], "10.00", None])
            ws.append([None, None, None, None, None, names["6090"], None, "10.00"])   # its continuation line
            truth["bad_date_rows"] = 2
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    truth["n_entries"] = len(entries)
    return truth


# ----------------------------------------------------------------------------- Phase 4 inputs
def _segments(c, months):
    """Constant-MRR segments for a customer: [(start_idx, end_idx_exclusive, mrr)]."""
    segs, cur = [], None
    for mi in range(months):
        v = c.mrr.get(mi, 0)
        if cur and cur[2] == v and v > 0:
            continue
        if cur and cur[2] > 0:
            segs.append((cur[0], mi, cur[2]))
        cur = (mi, None, v)
    if cur and cur[2] > 0:
        segs.append((cur[0], None, cur[2]))
    return segs


def export_mrr(world, path, kind: str) -> dict:
    """kind: monthly_mrr (long, text money) | wide_mrr (customers x months + Total row) | subscriptions."""
    from datetime import date as _d
    months = len(world.months)
    mon = lambda d: f"{MON[d.month-1]}-{str(d.year)[2:]}"
    wb = Workbook(); ws = wb.active
    if kind == "monthly_mrr":
        ws.append(["Customer", "Month", "MRR"])
        for c in world.customers:
            for mi in sorted(c.mrr):
                if c.mrr[mi]:
                    ws.append([c.billing_name, mon(world.months[mi]), f"${c.mrr[mi]/100:,.2f}"])
    elif kind == "wide_mrr":
        ws.append(["Monthly Recurring Revenue by Customer"]); ws.append([])
        ws.append(["Customer"] + [mon(m) for m in world.months])
        by_name = {}
        for c in world.customers:
            row = by_name.setdefault(c.billing_name, [0] * months)
            for mi, v in c.mrr.items():
                row[mi] += v
        for n, row in by_name.items():
            ws.append([n] + [None if v == 0 else v / 100 for v in row])
        ws.append(["Total"] + [sum(r[i] for r in by_name.values()) / 100 for i in range(months)])
    elif kind == "subscriptions":
        ws.append(["Customer Name", "Plan", "Price", "Billing Interval", "Start Date", "Canceled At"])
        for c in world.customers:
            for a, b, v in _segments(c, months):
                start = world.months[a].replace(day=1)
                end = world.months[b].replace(day=1) if b is not None else None
                price = v * 12 if c.interval == "annual" else v
                ws.append([c.crm_name, f"plan_{v}", f"{price/100:,.2f}", "year" if c.interval == "annual" else "month",
                           start, end])
    else:
        raise ValueError(kind)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return {"mrr_total": world.truth["mrr_total"]}


# ----------------------------------------------------------------------------- Phase 5 inputs
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from src.fde.core.periods import month_end

PLAN_DELTA = {"4010": Decimal("0.05"), "5010": Decimal("0.03"), "5020": Decimal("0"), "6010": Decimal("-0.02"),
              "6020": Decimal("0"), "6030": Decimal("0.10"), "6040": Decimal("-0.15"), "6050": Decimal("0.20"),
              "6060": Decimal("0"), "6090": Decimal("0.50"), "7000": Decimal("0")}


def pnl_truth(world, coa) -> dict:
    """Independent P&L aggregation from the generator's entries: {(month_end, code): natural-positive minor}."""
    nb = {e.account_code: e.normal_balance for e in coa}; st = {e.account_code: e.statement for e in coa}
    out = defaultdict(int)
    for e in world.entries:
        p = month_end(e["date"].year, e["date"].month)
        for a, dr, cr in e["lines"]:
            if st[a] == "income":
                out[(p, a)] += (dr - cr) if nb[a] == "debit" else (cr - dr)
    return {k: v for k, v in out.items() if v}


def export_budget(world, path, coa, *, layout: str = "wide", expenses_negative: bool = False,
                  omit: tuple = (), future_months: int = 3, aggressive: bool = False) -> dict:
    """Budget = actual x (1+delta) per account (known, so variance has exact truth). Plan-only account 4020 added."""
    truth = pnl_truth(world, coa)
    cls = {e.account_code: e.account_class for e in coa}
    names = _names(coa)
    months = list(world.months)
    y, m = months[-1].year, months[-1].month
    for _ in range(future_months):
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
        months.append(month_end(y, m))
    plan = {}
    accts = sorted({a for _, a in truth} | {"4020"})
    for a in accts:
        if a in omit:
            continue
        last = None
        for p in months:
            if p in world.months:
                act = truth.get((p, a), 0)
                v = int((Decimal(act) * (1 + PLAN_DELTA.get(a, Decimal("0")) + (Decimal("0.10") if aggressive else 0))).quantize(Decimal(1), rounding=ROUND_HALF_UP)) if a != "4020" else 5_000_00
                last = v
            else:
                v = last or 0
            plan[(p, a)] = v
    wb = Workbook(); ws = wb.active; ws.title = "Budget"
    mon = lambda d: f"{MON[d.month-1]}-{str(d.year)[2:]}"
    sg = lambda a, v: -v if (expenses_negative and cls.get(a) == "expense") else v
    rev = [a for a in accts if cls.get(a) == "revenue" and a not in omit]
    exp = [a for a in accts if cls.get(a) == "expense" and a not in omit]
    if layout == "wide":
        ws.append(["Operating Budget FY2025"]); ws.append(["Scenario: Base  (USD)"]); ws.append([])
        ws.append(["Account"] + [mon(p) for p in months])
        for grp, label in ((rev, "Total Revenue"), (exp, "Total Expenses")):
            for a in grp:
                ws.append([names[a]] + [(f"{sg(a, plan[(p, a)])/100:,.2f}" if (p, a) in plan else None) if i % 2 == 0 else sg(a, plan[(p, a)]) / 100
                                        for i, p in enumerate(months)])
            ws.append([label] + [sum(sg(a, plan[(p, a)]) for a in grp) / 100 for p in months])
    else:   # long, with Scenario column
        ws.append(["Scenario", "Account", "Month", "Budget"])
        for a in rev + exp:
            for p in months:
                ws.append(["Base", names[a], mon(p), sg(a, plan[(p, a)]) / 100])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return {"plan": plan, "actual": truth, "months": months, "classes": cls}


# ----------------------------------------------------------------------------- Phase 6 inputs
def export_invoices(world, path, *, defects: bool = False) -> dict:
    wb = Workbook(); ws = wb.active
    ws.append(["Invoice #", "Type", "Customer", "Issue Date", "Due Date", "Subtotal", "Tax", "Total", "Currency",
               "Status", "Service Start", "Term (months)", "Ref Invoice"])
    truth = {}
    rows = []
    for k, i in enumerate(world.invoices):
        total = i["amount_minor"] + i["tax_minor"]
        paid = any(p["invoice_id"] == i["invoice_id"] for p in world.payments)
        fmt = lambda d: d.isoformat() if k % 2 == 0 else f"{MON[d.month-1]} {d.day}, {d.year}"
        rows.append([i["invoice_id"], "Credit Note" if i["doc_type"] == "credit_note" else "Invoice", i["customer"],
                     fmt(i["issue_date"]), fmt(i["due_date"]), f"${i['amount_minor']/100:,.2f}", f"${i['tax_minor']/100:,.2f}",
                     f"${total/100:,.2f}", "USD", "paid" if paid else "sent", fmt(i["service_start"]), i["months"],
                     i["ref_invoice"]])
    for r in rows:
        ws.append(r)
    if defects:
        dup = list(rows[3]); ws.append(dup)                                   # duplicate invoice id
        bad = list(rows[5]); bad[0] = "INV-BAD1"; bad[7] = "$1.00"; ws.append(bad)   # total != subtotal + tax
        nocust = list(rows[6]); nocust[0] = "INV-NOCUST"; nocust[2] = ""; ws.append(nocust)
        truth = {"duplicate": 1, "bad_total": 1, "no_customer": 1}
    Path(path).parent.mkdir(parents=True, exist_ok=True); wb.save(path)
    return truth


def export_payments(world, path, *, defects: bool = False) -> dict:
    wb = Workbook(); ws = wb.active
    ws.append(["Payment ID", "Invoice #", "Payment Date", "Amount"])
    for p in world.payments:
        ws.append([p["payment_id"], p["invoice_id"], p["date"].strftime("%m/%d/%Y"), f"${p['amount_minor']/100:,.2f}"])
    if defects:
        ws.append(["PAY-ORPHAN", "INV-9999", "01/15/2025", "$10.00"])
    Path(path).parent.mkdir(parents=True, exist_ok=True); wb.save(path)
    return {"orphans": 1 if defects else 0}
