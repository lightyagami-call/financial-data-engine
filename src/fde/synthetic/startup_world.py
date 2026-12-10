"""One coherent synthetic startup — customers, subscriptions, invoices, payments, credit notes and a
double-entry GL that all agree with each other by construction.

Why one world: Phases 3-6 each need *known truth*, and the strongest cross-checks (MRR vs revenue,
AR vs GL, TB-derived vs supplied statements) only mean something if every artifact comes from the same
underlying company. Everything here is deterministic for a given seed. Amounts are integer minor units.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from src.fde.core.periods import month_end

TIERS = [4900, 9900, 19900, 49900, 99900]
_PRE = ["Acme", "Northwind", "Globex", "Initech", "Umbrella", "Hooli", "Stark", "Wayne", "Wonka", "Soylent",
        "Cyberdyne", "Tyrell", "Oscorp", "Aperture", "Vandelay", "Pied Piper", "Dunder", "Massive", "Gringotts",
        "Bluth", "Sterling", "Prestige", "Monarch", "Zenith", "Pioneer", "Summit", "Harbor", "Cobalt", "Ember",
        "Lumen", "Quartz", "Nimbus", "Vertex", "Orbit", "Helix", "Atlas", "Borealis", "Cascade", "Delta", "Echo"]
_SUF = ["Inc.", "LLC", "Ltd", "Corp.", "GmbH", "Co.", "Labs", "Systems"]


def _r(x: Decimal) -> int:
    return int(x.quantize(Decimal(1), rounding=ROUND_HALF_UP))


@dataclass
class Customer:
    key: str
    name: str
    billing_name: str
    crm_name: str
    start_idx: int
    interval: str
    taxed: bool
    mrr: dict = field(default_factory=dict)       # month_idx -> minor


@dataclass
class World:
    entity: str
    months: list
    customers: list
    invoices: list
    payments: list
    entries: list
    as_of: date
    truth: dict = field(default_factory=dict)


def _variant(name: str, rng: random.Random, kind: int) -> str:
    base, _, suf = name.rpartition(" ")
    if kind == 0:
        return name
    if kind == 1:
        return f"{base.upper()}, {suf.upper()}"
    if kind == 2:
        return f"{base} {'Incorporated' if suf.startswith('Inc') else suf.rstrip('.')}"
    return name.lower()


def generate_world(seed: int = 7, months: int = 12, n_customers: int = 40, start: date = date(2025, 1, 31),
                   entity: str = "ACME_SAAS") -> World:
    rng = random.Random(seed)
    mlist = []
    y, m = start.year, start.month
    for _ in range(months):
        mlist.append(month_end(y, m))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    as_of = mlist[-1]

    # ---- customers & MRR path -------------------------------------------------
    names = [f"{p} {rng.choice(_SUF)}" for p in rng.sample(_PRE, n_customers)]
    cust: list[Customer] = []
    for i, nm in enumerate(names):
        interval = "annual" if rng.random() < 0.2 else "monthly"
        c = Customer(key=f"C-{i+1:04d}", name=nm, billing_name=_variant(nm, rng, rng.choice([0, 0, 1, 2, 3])),
                     crm_name=_variant(nm, rng, rng.choice([0, 0, 0, 1])),
                     start_idx=min(months - 1, int(rng.random() ** 1.6 * months)), interval=interval,
                     taxed=rng.random() < 0.25)
        tier = rng.choice([0, 0, 1, 1, 2, 3])
        active, since = True, 0
        for mi in range(c.start_idx, months):
            if mi == c.start_idx:
                c.mrr[mi] = TIERS[tier]; continue
            prev = c.mrr.get(mi - 1, 0)
            if interval == "annual":
                if (mi - c.start_idx) % 12 != 0:
                    c.mrr[mi] = prev; continue
                if rng.random() < 0.2:
                    c.mrr[mi] = 0; continue
                c.mrr[mi] = prev or TIERS[tier]; continue
            if prev == 0:
                since += 1
                c.mrr[mi] = TIERS[tier] if (since >= 2 and rng.random() < 0.12) else 0
                continue
            r = rng.random()
            if r < 0.03:
                c.mrr[mi] = 0; since = 0
            elif r < 0.09 and tier < len(TIERS) - 1:
                tier += 1; c.mrr[mi] = TIERS[tier]
            elif r < 0.13 and tier > 0:
                tier -= 1; c.mrr[mi] = TIERS[tier]
            else:
                c.mrr[mi] = prev
        cust.append(c)
    # a deliberate NEAR-duplicate pair of DIFFERENT customers (identity resolution must not auto-merge)
    cust[1].name, cust[1].billing_name, cust[1].crm_name = "Blue River Analytics Inc.", "Blue River Analytics Inc.", "Blue River Analytics Inc."
    cust[2].name, cust[2].billing_name, cust[2].crm_name = "Blue River Analytic Labs Inc.", "Blue River Analytic Labs Inc.", "Blue River Analytic Labs Inc."

    # ---- invoices / payments / credit notes -----------------------------------
    invoices, payments, n_inv = [], [], 0
    for c in cust:
        for mi in sorted(c.mrr):
            mrr = c.mrr[mi]
            if mrr == 0:
                continue
            if c.interval == "annual" and (mi - c.start_idx) % 12 != 0:
                continue
            n_inv += 1
            amount = mrr * 12 if c.interval == "annual" else mrr
            issue = mlist[mi].replace(day=1)
            tax = _r(Decimal(amount) * Decimal("0.08")) if c.taxed else 0
            s_end_idx = min(mi + 11, months + 11) if c.interval == "annual" else mi
            invoices.append({
                "invoice_id": f"INV-{n_inv:04d}", "doc_type": "invoice", "customer_key": c.key,
                "customer": c.billing_name, "issue_date": issue, "due_date": issue + timedelta(days=30),
                "amount_minor": amount, "tax_minor": tax, "currency": "USD", "interval": c.interval,
                "service_start": issue, "months": 12 if c.interval == "annual" else 1, "month_idx": mi,
                "ref_invoice": None,
            })
    cn = 0
    monthly_inv = [i for i in invoices if i["interval"] == "monthly" and i["month_idx"] < months - 2]
    for inv in rng.sample(monthly_inv, min(3, len(monthly_inv))):
        cn += 1
        half = inv["amount_minor"] // 2
        tax = _r(Decimal(inv["tax_minor"]) / 2)
        invoices.append({**inv, "invoice_id": f"CN-{cn:03d}", "doc_type": "credit_note", "amount_minor": half,
                         "tax_minor": tax, "issue_date": mlist[inv["month_idx"] + 1].replace(day=15),
                         "due_date": mlist[inv["month_idx"] + 1].replace(day=15), "ref_invoice": inv["invoice_id"],
                         "month_idx": inv["month_idx"] + 1})
    for inv in [i for i in invoices if i["doc_type"] == "invoice"]:
        if rng.random() < 0.93:
            pay = inv["issue_date"] + timedelta(days=rng.randint(3, 55))
            if pay <= as_of:
                payments.append({"payment_id": f"PAY-{len(payments)+1:04d}", "invoice_id": inv["invoice_id"],
                                 "customer_key": inv["customer_key"], "date": pay,
                                 "amount_minor": inv["amount_minor"] + inv["tax_minor"]})

    # ---- double-entry GL ------------------------------------------------------
    entries, ne = [], 0
    def je(d, memo, lines, typ="Journal"):
        nonlocal ne
        ne += 1
        assert sum(l[1] for l in lines) == sum(l[2] for l in lines), memo
        entries.append({"entry_id": f"JE-{ne:05d}", "date": d, "memo": memo, "type": typ,
                        "lines": [l for l in lines if l[1] or l[2]]})

    je(mlist[0].replace(day=1), "Seed round", [("1000", 60_000_000, 0), ("3000", 0, 60_000_000)])
    je(mlist[min(1, months - 1)].replace(day=3), "Laptops", [("1500", 3_600_000, 0), ("1000", 0, 3_600_000)])
    if months > 2:
        je(mlist[2].replace(day=5), "Term loan", [("1000", 10_000_000, 0), ("2500", 0, 10_000_000)])
    credit = {i["ref_invoice"]: i for i in invoices if i["doc_type"] == "credit_note"}
    for inv in invoices:
        if inv["doc_type"] == "invoice":
            cr_acct = "2100" if inv["interval"] == "annual" else "4010"
            lines = [("1100", inv["amount_minor"] + inv["tax_minor"], 0), (cr_acct, 0, inv["amount_minor"]),
                     ("2200", 0, inv["tax_minor"])]
            je(inv["issue_date"], inv["invoice_id"], lines, "Invoice")
        else:
            lines = [("4010", inv["amount_minor"], 0), ("2200", inv["tax_minor"], 0),
                     ("1100", 0, inv["amount_minor"] + inv["tax_minor"])]
            je(inv["issue_date"], inv["invoice_id"], lines, "Credit Note")
    for p in payments:
        je(p["date"], p["payment_id"], [("1000", p["amount_minor"], 0), ("1100", 0, p["amount_minor"])], "Payment")
    ap_prev = 0
    for mi, me in enumerate(mlist):
        rel = 0
        for inv in invoices:
            if inv["doc_type"] == "invoice" and inv["interval"] == "annual" and 0 <= mi - inv["month_idx"] < 12:
                rel += inv["amount_minor"] // 12
        if rel:
            je(me, "Deferred revenue release", [("2100", rel, 0), ("4010", 0, rel)])
        rev_m = sum(c.mrr.get(mi, 0) for c in cust)
        pay_m = sum(p["amount_minor"] for p in payments if p["date"].year == me.year and p["date"].month == me.month)
        pay_amt = int(18_000_00 * (1 + 0.04 * mi) )
        fixed = [("6010", pay_amt), ("6020", 3_500_00), ("6030", 1_200_00 + 25_000 * (mi % 3)), ("6040", 2_500_00 + 15_000 * (mi % 4)),
                 ("6090", 40_000 + 9_000 * (mi % 5))]
        if mi % 2 == 1:
            fixed.append(("6050", 80_000))
        fees = _r(Decimal(pay_m) * Decimal("0.029"))
        host = _r(Decimal(rev_m) * Decimal("0.18")) + 50_000
        lines = [(a, v, 0) for a, v in fixed] + [("5020", fees, 0), ("5010", host, 0)]
        lines.append(("2000", 0, host))
        lines.append(("1000", 0, sum(v for _, v in fixed) + fees))
        je(me, "Monthly operating expenses", lines)
        if ap_prev:
            je(me, "Pay vendors", [("2000", ap_prev, 0), ("1000", 0, ap_prev)])
        ap_prev = host
        je(me, "Depreciation", [("6060", 100_000, 0), ("1510", 0, 100_000)]) if mi >= 1 else None
        if mi >= 2:
            je(me, "Loan interest", [("7000", 8_000, 0), ("1000", 0, 8_000)])

    # ---- independent truth ----------------------------------------------------
    mrr_total = {str(mlist[mi]): sum(c.mrr.get(mi, 0) for c in cust) for mi in range(months)}
    w = World(entity=entity, months=mlist, customers=cust, invoices=invoices, payments=payments,
              entries=entries, as_of=as_of)
    ar_by_inv = {}
    for inv in invoices:
        sign = 1 if inv["doc_type"] == "invoice" else -1
        ar_by_inv[inv["invoice_id"]] = sign * (inv["amount_minor"] + inv["tax_minor"])
    for p in payments:
        ar_by_inv[p["invoice_id"]] -= p["amount_minor"]
    w.truth = {"mrr_total": mrr_total, "n_customers": n_customers,
               "ar_closing_minor": sum(ar_by_inv.values()),
               "credit_notes_minor": sum(i["amount_minor"] for i in invoices if i["doc_type"] == "credit_note")}
    return w
