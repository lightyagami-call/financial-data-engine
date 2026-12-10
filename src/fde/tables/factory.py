"""Spec-driven validator for the finance-factory flat tables (invoices, payments, credit notes, MRR panel, budget plan).

Same philosophy as the GL validator: repair only what independent evidence in the SAME data fixes uniquely; otherwise quarantine.
Evidence used: arithmetic identities (invoice total, MRR waterfall, plan variance), the USD sibling column of every local amount,
the previous/next month of the same customer, the customer's other rows (segment, contract_start_date), and matching invoice totals.
Nothing is guessed.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Optional

from src.fde.core.periods import PeriodError
from src.fde.tables.core import RowResult, learn_conventions
from src.fde.tables.gl import cell_minor, _date, NEEDS_CORROBORATION

SPECS = {
    "invoices": dict(key=("invoice_id",), ccy="currency", dates=("invoice_date", "due_date"), month_src="invoice_date", cust="customer_id",
                     pairs=(("subtotal_minor", "subtotal_usd_minor"), ("discount_minor", "discount_usd_minor"), ("tax_minor", "tax_usd_minor"), ("total_minor", "total_usd_minor"))),
    "payments": dict(key=("payment_id",), ccy="currency", dates=("payment_date",), month_src="payment_date", cust="customer_id", inv="invoice_id",
                     pairs=(("amount_minor", "amount_usd_minor"),)),
    "credit_notes": dict(key=("credit_note_id",), ccy="currency", dates=("credit_note_date",), month_src="credit_note_date", cust="customer_id", inv="invoice_id",
                         pairs=(("subtotal_minor", "subtotal_usd_minor"), ("tax_minor", "tax_usd_minor"), ("total_minor", "total_usd_minor"))),
    "mrr_panel": dict(key=("customer_id", "month"), ccy="currency", dates=("contract_start_date", "contract_end_date"), month_src=None, cust="customer_id",
                      pairs=(), amounts=("opening_mrr_minor", "new_mrr_minor", "expansion_mrr_minor", "contraction_mrr_minor", "churn_mrr_minor",
                                         "reactivation_mrr_minor", "closing_mrr_minor", "mrr_usd_minor", "arr_minor", "ltv_minor")),
    "budget_plan": dict(key=("month", "account_code"), ccy=None, dates=(), month_src=None, pairs=(), amounts=("plan_usd_minor", "actual_usd_minor", "variance_usd_minor")),
}
FY = re.compile(r"FY(\d{2})-Q([1-4])")
ISOM = re.compile(r"\d{4}-\d{2}")
NON_USD_SIBLING_UNRELIABLE = {"payments": True, "credit_notes": True}  # calibrated: usd != local x fx on clean non-USD rows
_CUR_TABLE = [""]
NEG_OK = {"variance_usd_minor"}


def canon(s) -> str:
    return str(s).strip().upper().removesuffix("-DUP")


def _usd_ok(local, usd, ccy, month, fx) -> Optional[bool]:
    if local is None or usd is None:
        return None
    if ccy == "USD":
        return local == usd
    if NON_USD_SIBLING_UNRELIABLE.get(_CUR_TABLE[0]):
        return None
    try:
        return abs(local * float(fx[(month, ccy)]) - usd) <= 1
    except Exception:
        return None


def validate_table(name: str, rows: list[dict], fx: Optional[dict] = None, masters: Optional[dict] = None) -> list[RowResult]:
    sp = SPECS[name]; masters = masters or {}; _CUR_TABLE[0] = name
    conv = {c: learn_conventions([r[c] for r in rows]) for c in sp["dates"]}
    res = [RowResult(i, raw) for i, raw in enumerate(rows)]
    amt_fields = list(sp.get("amounts", ())) or [f for p in sp["pairs"] for f in p]
    seg_mode, seg_votes = {}, defaultdict(Counter)
    if name == "mrr_panel":
        cnt = Counter(r["segment"] for r in rows)
        canon_segs = {s for s, c in cnt.items() if c / len(rows) >= 0.01}
        for r in rows:
            if r["segment"] in canon_segs:
                seg_votes[canon(r["customer_id"])][r["segment"]] += 1
        for c, v in seg_votes.items():
            s, n = v.most_common(1)[0]
            if n / sum(v.values()) >= 0.9:
                seg_mode[c] = s
    vocab = {}
    if "status" in rows[0]:
        cs = Counter(r["status"] for r in rows)
        vocab = {s for s, c in cs.items() if c / len(rows) >= 0.01}
    start_votes = defaultdict(Counter)
    for r in res:
        raw = r.raw; need = False; bad = set()
        if vocab and raw["status"] not in vocab:
            r.q("status_cash_contradiction")

        dts = {}
        for c in sp["dates"]:
            try:
                d, kind = _date(raw[c], conv[c]); dts[c] = d; r.out[c] = d.isoformat()
                if kind:
                    r.repair(c, raw[c], d.isoformat(), kind, "mixed_date_formats" if kind == "reformat" else "excel_serial_dates")
            except PeriodError:
                r.q("impossible_dates")
        if name == "mrr_panel" and "contract_start_date" in dts:
            start_votes[canon(raw["customer_id"])][dts["contract_start_date"].isoformat()] += 1
        if name == "mrr_panel" and {"contract_start_date", "contract_end_date"} <= dts.keys() and dts["contract_end_date"] < dts["contract_start_date"]:
            r.q("contract_date_conflict")
        mraw = raw["month"].strip()
        if ISOM.fullmatch(mraw):
            r.out["month"] = mraw
            ms = sp["month_src"]
            if ms in dts and dts[ms].isoformat()[:7] != mraw:
                r.q("month_date_conflict")
        else:
            mm = FY.fullmatch(mraw); ms = sp["month_src"]
            if mm and ms in dts and 2000 + int(mm[1]) == dts[ms].year and (dts[ms].month - 1) // 3 + 1 == int(mm[2]):
                r.repair("month", mraw, dts[ms].isoformat()[:7], "fiscal-quarter from " + ms, "fiscal_period_strings"); r.out["month"] = dts[ms].isoformat()[:7]
            else:
                r.q("fiscal_period_strings")
        if sp.get("cust") and masters.get("customers") is not None and canon(raw[sp["cust"]]) not in masters["customers"]:
            r.q("orphan_foreign_key")
        if sp.get("inv") and masters.get("invoices") is not None and canon(raw[sp["inv"]]) not in masters["invoices"]:
            r.q("orphan_foreign_key")
        for f in amt_fields:
            v, kinds = cell_minor(raw[f])
            if v is None:
                bad.add(f); r.flags.append("null_na_tbd_nan_inf" if kinds == ["null"] else "unparseable_amount"); continue
            if ("sign" in kinds or "parentheses" in kinds) and f not in NEG_OK:
                v = abs(v)
            elif f in NEG_OK and ("sign" in kinds or "parentheses" in kinds):
                kinds = [k for k in kinds if k not in ("sign", "parentheses")]
            if kinds:
                r.repair(f, raw[f], v, "+".join(kinds), "amount_format"); need |= bool(NEEDS_CORROBORATION & set(kinds))
            r.out[f] = v
        r.out["_need"] = need; r.out["_bad"] = bad
        if name == "mrr_panel":
            if raw["segment"] != seg_mode.get(canon(raw["customer_id"]), raw["segment"]):
                r.repair("segment", raw["segment"], seg_mode[canon(raw["customer_id"])], "customer-modal", "segment_spelling_drift")
            elif raw["segment"] not in canon_segs:
                r.q("segment_spelling_drift")
    if name == "mrr_panel":
        start_mode = {}
        for c, v in start_votes.items():
            mc = v.most_common(2)
            s, n = mc[0]
            second_n = mc[1][1] if len(mc) > 1 else 0
            if n >= 3 and n >= 2 * second_n:
                start_mode[c] = s
        for r in res:
            if r.quarantine:
                continue
            cs = r.out.get("contract_start_date")
            ms = start_mode.get(canon(r.raw["customer_id"]))
            if cs and ms and cs != ms:
                r.q("contract_date_conflict")
    if name == "invoices" and masters.get("pay_sums") is not None:
        ps = masters["pay_sums"]; cns = masters.get("cn_invoices") or set()
        for r in res:
            if r.quarantine:
                continue
            tot = r.out.get("total_minor")
            if r.raw.get("status") == "PAID" and tot is not None and tot > 0:
                iid = canon(r.raw["invoice_id"])
                p = ps.get(iid, 0)
                if 0 < p < tot * 0.98 and iid not in cns:
                    r.q("status_cash_contradiction")
    for r in res:                                                  # ---- table identities / single-culprit solving ----
        if r.quarantine:
            continue
        _solve(name, sp, r, fx, masters)
    # ---- duplicates on the canonical key ----
    groups = defaultdict(list)
    for r in res:
        if r.out.get("month") is not None or "month" not in sp["key"]:
            groups[tuple(canon(r.out.get(k, r.raw[k])) for k in sp["key"])].append(r)
    mrr_single = {}
    if name == "mrr_panel":
        for key, g in groups.items():
            if len(g) == 1 and g[0].quarantine is None:
                mrr_single[key] = g[0]
    for key, g in groups.items():
        if len(g) == 1:
            continue
        fp = lambda x: tuple(sorted((k, str(v)) for k, v in x.out.items() if not k.startswith("_")))
        if len({fp(x) for x in g}) == 1:
            keep = next((x for x in g if tuple(str(x.raw[k]).strip() for k in sp["key"]) == tuple(str(canon(x.out.get(k, x.raw[k]))) for k in sp["key"])), g[0])
        else:
            good = [x for x in g if x.quarantine is None and not x.out.get("_unverified")]
            keep = good[0] if len(good) == 1 else None
            if keep is None and len(good) > 1 and name == "payments" and masters.get("invoice_info"):
                matched = []
                for x in good:
                    info = masters["invoice_info"].get(canon(x.raw.get("invoice_id", "")))
                    if info and info[0] == canon(x.raw.get("customer_id", "")) and info[1] == str(x.raw.get("currency", "")).strip().upper() and x.out.get("amount_minor") == info[2]:
                        matched.append(x)
                if len(matched) == 1:
                    keep = matched[0]
            if keep is None and len(good) > 1 and name == "mrr_panel":
                cust, mo = key
                pr = mrr_single.get((cust, _prev(mo)))
                nx = mrr_single.get((cust, _next(mo)))
                if pr is not None or nx is not None:
                    ok_chain = [
                        x for x in good
                        if (pr is None or x.out.get("opening_mrr_minor") == pr.out.get("closing_mrr_minor"))
                        and (nx is None or x.out.get("closing_mrr_minor") == nx.out.get("opening_mrr_minor"))
                    ]
                    if len(ok_chain) == 1:
                        keep = ok_chain[0]
        for x in g:
            if x is not keep:
                x.q("duplicate_row")
        if keep is None:
            for x in g:
                x.q("near_duplicate_conflict")
    if name == "mrr_panel":
        _chain(res)
        for r in res:
            if r.quarantine:
                continue
            o = r.out; cl = o.get("closing_mrr_minor")
            if cl is None or any(f in o["_bad"] for f in ("mrr_usd_minor", "ltv_minor", "closing_mrr_minor")):
                r.q("null_na_tbd_nan_inf"); continue
            if o.get("arr_minor") != cl * 12:                               # calibrated: arr == closing x 12 on 100% of clean rows
                r.repair("arr_minor", r.raw["arr_minor"], cl * 12, "recompute(derived)", "derived_formula_break"); o["arr_minor"] = cl * 12
    for r in res:
        if r.quarantine:
            continue
        for k in sp["key"]:
            if k == "month":
                continue
            ck = canon(r.raw[k])
            if str(r.raw[k]) != ck:
                r.out[k] = ck
                r.repair(k, r.raw[k], ck, "canonical-key", "duplicate_key_variant")
    return [r.finish() for r in res]


def _solve(name, sp, r, fx, masters=None):
    o, bad = r.out, r.out["_bad"]
    ccy = r.raw.get(sp["ccy"]) if sp.get("ccy") else None
    month = o.get("month")
    if name in ("invoices", "credit_notes"):
        has_disc = name == "invoices"
        f_sub, f_tax, f_tot = "subtotal_minor", "tax_minor", "total_minor"; f_disc = "discount_minor"
        names = [f_sub] + ([f_disc] if has_disc else []) + [f_tax, f_tot]
        def ident(v): return v[f_sub] - (v[f_disc] if has_disc else 0) + v[f_tax] == v[f_tot]
        vals = {f: o.get(f) for f in names}
        culprits = set(bad) | {f for f in names if f not in bad and _usd_ok(vals[f], o.get(dict(sp["pairs"])[f]), ccy, month, fx) is False}
        if has_disc and vals.get(f_disc) is not None and vals.get(f_sub) is not None and vals[f_disc] > vals[f_sub]:
            culprits.add(f_disc)
        if not culprits and all(vals[f] is not None for f in names):
            if ident(vals):
                if o["_need"] and not all(_usd_ok(vals[f], o.get(dict(sp["pairs"])[f]), ccy, month, fx) for f in names):
                    r.q("amount_repair_uncorroborated"); o["_unverified"] = True
                return
            culprits = {f_tot}                                       # all fields agree with USD but identity breaks: total is the derived field
        if len(culprits) != 1:
            r.q("derived_formula_break" if culprits else "unverifiable"); o["_unverified"] = True; return
        c = next(iter(culprits)); v = dict(vals)
        v[c] = 0                                                      # solve the single unknown by the identity
        rest = {f_sub: v[f_tot] + (v[f_disc] if has_disc else 0) - v[f_tax], f_tax: v[f_tot] - v[f_sub] + (v[f_disc] if has_disc else 0),
                f_tot: v[f_sub] - (v[f_disc] if has_disc else 0) + v[f_tax], f_disc: v.get(f_sub, 0) + v[f_tax] - v[f_tot]}
        if any(vals[f] is None for f in names if f != c):
            r.q("unverifiable"); return
        new = rest[c]
        ok = new >= 0 and _usd_ok(new, o.get(dict(sp["pairs"])[c]), ccy, month, fx) is True
        if ok:
            r.repair(c, r.raw[c], new, "identity+usd-sibling", "derived_formula_break"); o[c] = new
        else:
            r.q("derived_formula_break")
        return
    if name == "payments":
        f, u = "amount_minor", "amount_usd_minor"
        inv_info = (masters or {}).get("invoice_info", {}).get(canon(r.raw.get("invoice_id", "")))
        inv_match = (inv_info is not None and inv_info[0] == canon(r.raw.get("customer_id", ""))
                     and inv_info[1] == str(ccy or "").strip().upper())
        if f in bad:
            if ccy == "USD" and o.get(u) is not None:
                r.repair(f, r.raw[f], o[u], "usd-sibling (USD)", "null_na_tbd_nan_inf"); o[f] = o[u]
            else:
                r.q("null_na_tbd_nan_inf")
            return
        if o.get(u) is not None and _usd_ok(o[f], o[u], ccy, month, fx) is False:
            r.q("amount_usd_inconsistent")
        elif o["_need"]:
            ok = _usd_ok(o.get(f), o.get(u), ccy, month, fx) is True or (inv_match and o.get(f) == inv_info[2])
            if not ok:
                r.q("amount_repair_uncorroborated")
        return
    if name == "budget_plan":
        p, a, v = (o.get(k) for k in ("plan_usd_minor", "actual_usd_minor", "variance_usd_minor"))
        miss = [k for k in ("plan_usd_minor", "actual_usd_minor", "variance_usd_minor") if o.get(k) is None]
        if len(miss) > 1:
            r.q("unverifiable"); return
        if len(miss) == 1:
            k = miss[0]
            if any(f in r.repairs for f in ("plan_usd_minor", "actual_usd_minor", "variance_usd_minor") if f != k):
                r.q("unverifiable"); return
            new = {"plan_usd_minor": a - v if a is not None and v is not None else None,
                   "actual_usd_minor": p + v if p is not None and v is not None else None,
                   "variance_usd_minor": a - p if a is not None and p is not None else None}[k]
            r.repair(k, r.raw[k], new, "identity", "null_na_tbd_nan_inf"); o[k] = new; return
        if a - p != v:
            r.q("derived_formula_break" if not o["_need"] else "amount_repair_uncorroborated")
        return
    if name == "mrr_panel":
        names = ["opening_mrr_minor", "new_mrr_minor", "expansion_mrr_minor", "contraction_mrr_minor", "churn_mrr_minor", "reactivation_mrr_minor", "closing_mrr_minor"]
        if bad & set(names):
            o["_pending"] = True; return
        o["_wf"] = o["opening_mrr_minor"] + o["new_mrr_minor"] + o["expansion_mrr_minor"] + o["reactivation_mrr_minor"] - o["contraction_mrr_minor"] - o["churn_mrr_minor"]
        if o["_wf"] != o["closing_mrr_minor"]:
            o["_pending"] = True


def _chain(res):
    by = defaultdict(list)
    for r in res:
        if r.out.get("month") and r.quarantine is None:
            by[canon(r.raw["customer_id"])].append(r)
    for c, rs in by.items():
        rs.sort(key=lambda x: x.out["month"])
        for k, r in enumerate(rs):
            o = r.out
            if not o.get("_pending"):
                if k and rs[k - 1].out.get("closing_mrr_minor") is not None and o["opening_mrr_minor"] != rs[k - 1].out["closing_mrr_minor"] and rs[k - 1].out["month"] == _prev(o["month"]):
                    o["_pending"] = True
                else:
                    continue
            prev = rs[k - 1].out.get("closing_mrr_minor") if k and rs[k - 1].out["month"] == _prev(o["month"]) else None
            nxt = rs[k + 1].out.get("opening_mrr_minor") if k + 1 < len(rs) and rs[k + 1].out["month"] == _next(o["month"]) else None
            parts = lambda op, cl: (op + o.get("new_mrr_minor", 0) + o.get("expansion_mrr_minor", 0) + o.get("reactivation_mrr_minor", 0) - o.get("contraction_mrr_minor", 0) - o.get("churn_mrr_minor", 0) == cl)
            op, cl = o.get("opening_mrr_minor"), o.get("closing_mrr_minor")
            solved = False
            if op is not None and cl is not None and prev is not None and parts(prev, cl):              # opening is the culprit
                r.repair("opening_mrr_minor", r.raw["opening_mrr_minor"], prev, "previous closing", "waterfall_chain_break"); o["opening_mrr_minor"] = prev; solved = True
            elif op is not None and nxt is not None and all(o.get(f) is not None for f in ("new_mrr_minor", "expansion_mrr_minor", "reactivation_mrr_minor", "contraction_mrr_minor", "churn_mrr_minor")):
                calc = op + o["new_mrr_minor"] + o["expansion_mrr_minor"] + o["reactivation_mrr_minor"] - o["contraction_mrr_minor"] - o["churn_mrr_minor"]
                if calc == nxt and calc >= 0:                                                            # closing is the culprit, corroborated by next opening
                    r.repair("closing_mrr_minor", r.raw["closing_mrr_minor"], calc, "waterfall + next opening", "derived_formula_break"); o["closing_mrr_minor"] = calc; solved = True
            if not solved:
                r.q("waterfall_chain_break")


def _prev(m):
    y, mo = int(m[:4]), int(m[5:]); y, mo = (y, mo - 1) if mo > 1 else (y - 1, 12); return f"{y:04d}-{mo:02d}"


def _next(m):
    y, mo = int(m[:4]), int(m[5:]); y, mo = (y, mo + 1) if mo < 12 else (y + 1, 1); return f"{y:04d}-{mo:02d}"
