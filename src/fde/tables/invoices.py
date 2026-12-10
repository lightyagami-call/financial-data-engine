"""Invoice table validator. Declared: dates are DD/MM when slash-separated (date_order='DMY')."""
from __future__ import annotations

import re
from decimal import Decimal

from src.fde.core.money import MoneyError
from src.fde.core.periods import parse_period, PeriodError
from src.fde.tables.core import RowResult, has_ctrl, money, close, learn_conventions, parse_with_conventions, keeper_index

PLANS = {"Starter", "Growth", "Scale", "Enterprise"}
CUST = re.compile(r"^CUST-\d{5}$")


def validate_invoices(rows: list[dict], customer_master: set | None = None, date_order: str = "DMY") -> list[RowResult]:
    out, seen = [], {}
    keep = keeper_index([r["invoice_id"] for r in rows], lambda s: s.strip().upper())
    conv = learn_conventions([r["invoice_date"] for r in rows])      # {"/": "DMY", "-": "MDY", ...} learned from the data
    for i, raw in enumerate(rows):
        r = RowResult(i, raw)
        iid = raw["invoice_id"].strip().upper()
        if keep[iid] != i:
            r.q("duplicate_invoice_id"); out.append(r.finish()); continue
        cust = raw["customer_id"].strip()
        if not CUST.match(cust) or (customer_master is not None and cust not in customer_master):
            r.q("orphan_customer_fk")
        if has_ctrl(raw["plan_tier"]) or raw["plan_tier"].strip() not in PLANS:
            r.q("control_char_corrupt")
        try:
            qty = int(Decimal(raw["quantity"].strip()))
            if qty <= 0:
                r.q("negative_quantity")
        except Exception:
            r.q("negative_quantity")
        try:                                                      # dates
            inv = parse_with_conventions(raw["invoice_date"], conv)
            r.out["invoice_date"] = inv.isoformat()
            if raw["invoice_date"] != inv.isoformat():
                r.repair("invoice_date", raw["invoice_date"], inv.isoformat(), "reformat", "mixed_date_fmt")
        except PeriodError:
            r.q("invalid_calendar_date"); inv = None
        try:
            cs = parse_with_conventions(raw["contract_start_date"], conv)
            if inv and inv < cs:
                r.q("contract_date_conflict")
        except PeriodError:
            r.q("invalid_calendar_date")
        try:                                                      # amounts
            sub, disc, tax = (money(raw[k]) for k in ("subtotal", "discount_amount", "tax_amount"))
            paid = money(raw["amount_paid"])
            tot_raw = raw["total_amount"]
            try:
                tot = money(tot_raw)
            except MoneyError:
                tot = None
            derived = sub - disc + tax if None not in (sub, disc, tax) else None
            if tot is None:                                       # single unknown -> solve by the identity, corroborate by cash
                if derived is None:
                    r.q("dirty_currency_str")
                else:
                    status = raw["payment_status"].strip()
                    corroborated = status == "PAID" and paid is not None and close(paid, derived)
                    r.repair("total_amount", tot_raw, derived, "identity" + ("+cash" if corroborated else ""), "dirty_currency_str")
            else:
                if tot_raw != f"{tot}" and tot_raw != f"{float(tot)}":         # unstripped: padding/tabs ARE the dirt
                    r.repair("total_amount", tot_raw, tot, "parse", "dirty_currency_str")
                if derived is not None and not close(tot, derived):
                    r.q("arithmetic_tieout_break")
                else:
                    r.out["total_amount"] = tot
            if raw["payment_status"].strip() == "PAID" and paid is not None and paid == 0:
                r.q("status_paid_zero_cash")
        except MoneyError:
            r.q("dirty_currency_str")
        out.append(r.finish())
    return out
