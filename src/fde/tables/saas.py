"""SaaS customer-month panel validator. Uses cross-row evidence (the panel is 46 months per customer):
segment = the customer's modal canonical segment; churn rate = the segment's modal rate; closing MRR is DERIVED from its
components and corroborated by next month's opening; ARR and LTV are derived."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from src.fde.core.money import MoneyError
from src.fde.core.periods import PeriodError
from src.fde.tables.core import RowResult, money, month_grain, close, modal, keeper_index

SEGS = {"SMB", "Mid-Market", "Enterprise"}


def validate_saas(rows: list[dict]) -> list[RowResult]:
    res = [RowResult(i, raw) for i, raw in enumerate(rows)]
    seg_votes, cr_by_seg = defaultdict(list), defaultdict(list)
    for raw in rows:
        if raw["segment"] in SEGS:
            seg_votes[raw["customer_id"]].append(raw["segment"])
            try:
                cr_by_seg[raw["segment"]].append(str(money(raw["monthly_churn_rate"])))
            except Exception:
                pass
    seg_of = {c: modal(v, 0.9) for c, v in seg_votes.items()}
    cr_of = {s: modal(v, 0.9) for s, v in cr_by_seg.items()}
    keep = keeper_index([r["record_id"] for r in rows], lambda s: s.strip().upper())
    by_cust = defaultdict(list)
    for r in res:
        raw = r.raw
        if keep[raw["record_id"].strip().upper()] != r.idx:
            r.q("duplicate_panel_row"); continue
        try:
            m = month_grain(raw["cohort_month"]); r.out["cohort_month"] = m.isoformat()
            if raw["cohort_month"].strip() != m.isoformat():
                r.repair("cohort_month", raw["cohort_month"], m.isoformat(), "month-grain", "mixed_date_fmt")
        except PeriodError:
            r.q("invalid_cohort_month"); m = None
        r.out["_m"] = m
        by_cust[raw["customer_id"]].append(r)
        seg = raw["segment"]
        if seg not in SEGS:                                    # NOT casing-normalised: the dirty value may contradict the customer
            ms = seg_of.get(raw["customer_id"])
            if ms:
                r.repair("segment", seg, ms, "customer-modal", "segment_casing_drift")
            else:
                r.q("segment_casing_drift")
        else:
            r.out["segment"] = seg
    for cust, rs in by_cust.items():
        rs.sort(key=lambda x: (x.out["_m"] is None, x.out["_m"]))
        for k, r in enumerate(rs):
            if r.quarantine:
                continue
            raw = r.raw
            try:
                op, nw, ex, re_, co, ch = (money(raw[f]) for f in ("opening_mrr", "new_mrr", "expansion_mrr", "reactivation_mrr", "contraction_mrr", "churned_mrr"))
                cl_raw = raw["closing_mrr"]
                try: cl = money(cl_raw)
                except MoneyError: cl = None
                calc = op + nw + ex + re_ - co - ch
                nxt = rs[k + 1].raw.get("opening_mrr") if k + 1 < len(rs) else None
                if cl is None or not close(cl, calc):
                    corroborated = nxt is not None and close(money(nxt), calc)
                    if calc >= 0 and (corroborated or nxt is None):
                        r.repair("closing_mrr", cl_raw, calc, "identity" + ("+next-opening" if corroborated else ""), "mrr_waterfall_chain_break")
                        cl = calc
                    else:
                        r.q("mrr_waterfall_chain_break"); continue
                if cl < 0:
                    r.q("negative_closing_mrr"); continue
                r.out["closing_mrr"] = cl
                arr = money(raw["arr"])
                if arr is None or not close(arr, cl * 12, "0.05"):
                    r.repair("arr", raw["arr"], (cl * 12).quantize(Decimal("0.01")), "recompute(derived)", "arr_10x_mismatch")
                gm = money(raw["gross_margin_pct"])
                if gm is None or not (0 <= gm <= 1):
                    r.q("impossible_gross_margin"); continue
                seg = r.out.get("segment")
                cr = money(raw["monthly_churn_rate"]) if raw["monthly_churn_rate"].strip() else None
                exp_cr = cr_of.get(seg)
                if exp_cr is not None and (cr is None or cr <= 0 or not close(cr, Decimal(exp_cr), "0.0001")):
                    cr = Decimal(exp_cr)
                    r.flags.append("monthly_churn_rate")
                try:
                    ltv_raw = money(raw["ltv"])
                except MoneyError:
                    ltv_raw = None
                ltv = (cl * gm / cr).quantize(Decimal("0.01")) if cr and cr > 0 else None
                if ltv is not None and (ltv_raw is None or not close(ltv_raw, ltv, "0.05")):
                    r.repair("ltv", raw["ltv"], ltv, "recompute(derived)", "div_zero_ltv_inf")
                cac_raw = raw["cac"]
                try:
                    cac = money(cac_raw)
                    if cac is None:
                        r.q("dirty_currency_str"); continue
                    if cac_raw not in (f"{cac}", f"{float(cac)}"):
                        r.repair("cac", cac_raw, cac, "parse", "dirty_currency_str")
                except MoneyError:
                    r.q("dirty_currency_str")
            except MoneyError:
                r.q("dirty_currency_str")
    return [r.finish() for r in res]
