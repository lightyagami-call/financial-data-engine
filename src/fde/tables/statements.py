"""M3 — Validator for finance-factory financial statements (P&L, Balance Sheet, Cash Flow, Trial Balance).

Supports both raw CSV rows and raw Excel (.xlsx) exports with title/subtitle, "Section:", and "Subtotal" divider rows.
Repairs only what the statement's own accounting identities and cross-month continuity prove uniquely; otherwise quarantines.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from src.fde.tables.core import RowResult
from src.fde.tables.gl import cell_minor

FY = re.compile(r"FY(\d{2})-Q([1-4])")
ISOM = re.compile(r"\d{4}-\d{2}")

STMT_SPECS = {
    "pnl_statement": dict(code="account_code", amounts=("amount_usd_minor",)),
    "balance_sheet": dict(code="account_code", amounts=("amount_usd_minor",)),
    "cash_flow": dict(code="line_code", amounts=("amount_usd_minor",)),
    "trial_balance": dict(code="account_code", amounts=("opening_balance_usd_minor", "debit_usd_minor", "credit_usd_minor", "closing_balance_usd_minor")),
}

# Calibrated on CLEAN data: codes/columns that are strictly non-negative (>= 0) on 100% of clean rows
NON_NEG_CODES = {
    "pnl_statement": {"4000", "5000", "GP", "6000", "6100", "6200", "6500"},
    "balance_sheet": {"1000", "1100", "1500", "TOT_A", "2000", "2100", "TOT_L", "3000", "TOT_E"},
    "cash_flow": {"DEPR", "BEG_CASH", "END_CASH"},
}
TB_NON_NEG_COLS = {"debit_usd_minor", "credit_usd_minor"}


def canon_stmt(s) -> str:
    return str(s).strip().upper().removesuffix("-DUP")


def read_statement_xlsx(path: str | Path) -> list[dict]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active
    headers = None
    out = []
    for row in ws.iter_rows(values_only=True):
        vals = [("" if v is None else str(v)) for v in row]
        if not any(v.strip() for v in vals):
            continue
        if headers is None:
            if "row_uid" in vals or any(v.strip() in ("account_code", "line_code") for v in vals):
                headers = [v.strip() for v in vals]
            continue
        first = vals[0].strip()
        if first.startswith("Section:") or first.startswith("Subtotal") or not any(v.strip() for v in vals[1:]):
            continue
        out.append(dict(zip(headers, vals)))
    return out


def _quarter_months(fy_str: str) -> list[str]:
    m = FY.fullmatch(fy_str.strip())
    if not m:
        return []
    yr = 2000 + int(m[1])
    q = int(m[2])
    s = (q - 1) * 3 + 1
    return [f"{yr:04d}-{mo:02d}" for mo in range(s, s + 3)]


def validate_statement(name: str, rows: list[dict]) -> list[RowResult]:
    sp = STMT_SPECS[name]
    code_col = sp["code"]
    amt_cols = sp["amounts"]
    res = [RowResult(i, raw) for i, raw in enumerate(rows)]

    name_mode = {}
    if name == "trial_balance" and rows and "account_name" in rows[0]:
        nv = defaultdict(Counter)
        for r in rows:
            nv[canon_stmt(r[code_col])][r["account_name"]] += 1
        for c, cnt in nv.items():
            nm, n = cnt.most_common(1)[0]
            if n / sum(cnt.values()) >= 0.7:
                name_mode[c] = nm

    seen_month_codes = defaultdict(set)
    non_neg_set = NON_NEG_CODES.get(name, set())
    for r in res:
        raw = r.raw
        mraw = raw["month"].strip()
        code = canon_stmt(raw[code_col])
        if ISOM.fullmatch(mraw):
            r.out["month"] = mraw
            seen_month_codes[mraw].add(code)
        else:
            r.out["_fy_month"] = mraw
        if name == "trial_balance" and code in name_mode and raw.get("account_name") != name_mode[code]:
            r.repair("account_name", raw["account_name"], name_mode[code], "code-modal", "gl_name_variant_wrong")
            r.out["account_name"] = name_mode[code]
        bad = set()
        paren_cols = set()
        for f in amt_cols:
            v, kinds = cell_minor(raw[f])
            if v is None:
                bad.add(f)
                r.flags.append("null_na_tbd_nan_inf" if kinds == ["null"] else "unparseable_amount")
                continue
            is_non_neg = (f in TB_NON_NEG_COLS) if name == "trial_balance" else (code in non_neg_set)
            if v < 0 and is_non_neg:
                v = abs(v)
                r.repair(f, raw[f], v, "+".join(kinds), "sign_reversal")
            else:
                if "parentheses" in kinds:
                    paren_cols.add(f)
                fmt_kinds = [k for k in kinds if k not in ("sign", "parentheses")]
                if fmt_kinds:
                    r.repair(f, raw[f], v, "+".join(fmt_kinds), "amount_format")
            r.out[f] = v
        r.out["_bad"] = bad
        r.out["_paren"] = paren_cols

    for r in res:
        fy_m = r.out.get("_fy_month")
        if not fy_m:
            continue
        code = canon_stmt(r.raw[code_col])
        q_months = _quarter_months(fy_m)
        missing_in = [m for m in q_months if m in seen_month_codes and code not in seen_month_codes[m]]
        if len(missing_in) == 1:
            m = missing_in[0]
            r.out["month"] = m
            seen_month_codes[m].add(code)
            r.repair("month", fy_m, m, "unique missing month in quarter", "fiscal_period_strings")
        else:
            r.q("fiscal_period_strings")

    groups = defaultdict(list)
    for r in res:
        m = r.out.get("month")
        if m is not None:
            groups[(m, canon_stmt(r.raw[code_col]))].append(r)

    ambig_groups = {}
    for key, g in groups.items():
        if len(g) == 1:
            continue
        fp = lambda x: tuple(sorted((k, str(v)) for k, v in x.out.items() if not k.startswith("_")))
        if len({fp(x) for x in g}) == 1:
            keep = next((x for x in g if str(x.raw[code_col]).strip() == key[1] and x.raw["month"].strip() == key[0]), g[0])
            for x in g:
                if x is not keep:
                    x.q("duplicate_row")
        else:
            good = [x for x in g if x.quarantine is None and not x.out["_bad"]]
            if len(good) == 1:
                for x in g:
                    if x is not good[0]:
                        x.q("duplicate_row")
            elif len(good) > 1:
                ambig_groups[key] = good
            else:
                for x in g:
                    x.q("near_duplicate_conflict")

    if name == "trial_balance":
        _solve_trial_balance(res, groups, ambig_groups)
    else:
        _solve_single_amount_statement(name, res, groups, ambig_groups)

    for r in res:
        if r.quarantine:
            continue
        ck = canon_stmt(r.raw[code_col])
        if str(r.raw[code_col]) != ck:
            r.out[code_col] = ck
            r.repair(code_col, r.raw[code_col], ck, "canonical-key", "duplicate_key_variant")

    return [r.finish() for r in res]


def _eq_defs(name: str):
    if name == "pnl_statement":
        return [
            ([("4000", 1), ("5000", -1)], "GP"),
            ([("GP", 1), ("6000", -1), ("6100", -1), ("6200", -1)], "EBITDA"),
            ([("EBITDA", 1), ("6500", -1)], "NI"),
        ]
    if name == "balance_sheet":
        return [
            ([("1000", 1), ("1100", 1), ("1500", 1)], "TOT_A"),
            ([("2000", 1), ("2100", 1)], "TOT_L"),
            ([("3000", 1), ("3100", 1)], "TOT_E"),
            ([("TOT_L", 1), ("TOT_E", 1)], "TOT_A"),
        ]
    if name == "cash_flow":
        return [
            ([("NI", 1), ("DEPR", 1), ("D_AR", 1), ("D_TAX", 1), ("D_DEF", 1)], "CFO"),
            ([("CFO", 1), ("CFI", 1), ("CFF", 1)], "NET_CF"),
            ([("BEG_CASH", 1), ("NET_CF", 1)], "END_CASH"),
        ]
    return []


def _solve_single_amount_statement(name: str, res: list[RowResult], groups: dict, ambig_groups: dict):
    eqs = _eq_defs(name)
    by_m = defaultdict(dict)
    for (m, c), g in groups.items():
        if (m, c) in ambig_groups:
            continue
        active = [x for x in g if x.quarantine is None]
        if len(active) == 1:
            by_m[m][c] = active[0]

    for (m, c), good in list(ambig_groups.items()):
        vals = {cc: rr.out.get("amount_usd_minor") for cc, rr in by_m[m].items() if rr.out.get("amount_usd_minor") is not None}
        rel_eqs = [eq for eq in eqs if eq[1] == c or any(t[0] == c for t in eq[0])]
        passing = []
        for cand in good:
            v = cand.out.get("amount_usd_minor")
            if v is None:
                continue
            test_vals = dict(vals)
            test_vals[c] = v
            ok_cnt, tot_cnt = 0, 0
            for lhs, rhs in rel_eqs:
                if rhs in test_vals and all(t[0] in test_vals for t in lhs):
                    tot_cnt += 1
                    if sum(s * test_vals[t] for t, s in lhs) == test_vals[rhs]:
                        ok_cnt += 1
            if tot_cnt > 0 and ok_cnt == tot_cnt:
                passing.append(cand)
        if len(passing) == 1:
            keep = passing[0]
            by_m[m][c] = keep
            for x in groups[(m, c)]:
                if x is not keep:
                    x.q("duplicate_row")
        else:
            for x in groups[(m, c)]:
                x.q("near_duplicate_conflict")

    # Build equation count per code (codes appearing in >= 2 equations have an independent check!)
    eq_count = Counter()
    for lhs, rhs in eqs:
        eq_count[rhs] += 1
        for t, _ in lhs:
            eq_count[t] += 1

    months = sorted(by_m.keys())
    for m, cmap in by_m.items():
        # First fix sign_reversal / parentheses on complete equations
        for _ in range(3):
            changed = False
            for lhs, rhs in eqs:
                terms = list(lhs) + [(rhs, -1)]
                if not all(code in cmap and cmap[code].out.get("amount_usd_minor") is not None for code, _ in terms):
                    continue
                cur_sum = sum(s * cmap[c2].out["amount_usd_minor"] for c2, s in terms)
                if cur_sum != 0:
                    flips = [(c2, -cmap[c2].out["amount_usd_minor"]) for c2, s in terms if cur_sum - 2 * s * cmap[c2].out["amount_usd_minor"] == 0]
                    if len(flips) == 1:
                        c2, new_v = flips[0]
                        r = cmap[c2]
                        r.repair("amount_usd_minor", r.raw["amount_usd_minor"], new_v, "sign-flip(identity)", "sign_reversal")
                        r.out["amount_usd_minor"] = new_v
                        changed = True
            if not changed:
                break

        # Next solve missing (null/TBD/inf) ONLY when corroborated by >= 2 independent equations
        # (or when solving a subtotal/total whose components are all clean & balanced by a 2nd eq).
        for _ in range(3):
            changed = False
            for lhs, rhs in eqs:
                terms = list(lhs) + [(rhs, -1)]
                if not all(code in cmap for code, _ in terms):
                    continue
                missing = [code for code, _ in terms if cmap[code].out.get("amount_usd_minor") is None]
                if len(missing) != 1:
                    continue
                target = missing[0]
                # Require independent corroboration: target must appear in another equation that can verify the solution
                other_eqs = [eq for eq in eqs if (eq[0] != lhs or eq[1] != rhs) and (eq[1] == target or any(t[0] == target for t in eq[0]))]
                target_s = next(s for c2, s in terms if c2 == target)
                known_sum = sum(s * cmap[c2].out["amount_usd_minor"] for c2, s in terms if c2 != target)
                sol = -known_sum // target_s
                verified = False
                for olhs, orhs in other_eqs:
                    oterms = list(olhs) + [(orhs, -1)]
                    if all(c2 == target or (c2 in cmap and cmap[c2].out.get("amount_usd_minor") is not None) for c2, _ in oterms):
                        osum = sum(s * (sol if c2 == target else cmap[c2].out["amount_usd_minor"]) for c2, s in oterms)
                        if osum == 0:
                            verified = True
                            break
                if verified:
                    r = cmap[target]
                    r.repair("amount_usd_minor", r.raw["amount_usd_minor"], sol, "2-eq corroborated", "null_na_tbd_nan_inf")
                    r.out["amount_usd_minor"] = sol
                    r.out["_bad"].discard("amount_usd_minor")
                    changed = True
            if not changed:
                break

    # Cross-month Cash Flow chain: END_CASH[m-1] == BEG_CASH[m] (corroborates BEG_CASH or END_CASH!)
    if name == "cash_flow":
        for idx, m in enumerate(months):
            if idx > 0:
                pm = months[idx - 1]
                y, mo = int(pm[:4]), int(pm[5:])
                ny, nmo = (y, mo + 1) if mo < 12 else (y + 1, 1)
                if m == f"{ny:04d}-{nmo:02d}":
                    prev_end = by_m[pm].get("END_CASH")
                    cur_beg = by_m[m].get("BEG_CASH")
                    ncf = by_m[m].get("NET_CF")
                    ec = by_m[m].get("END_CASH")
                    if prev_end and cur_beg:
                        pv = prev_end.out.get("amount_usd_minor")
                        cv = cur_beg.out.get("amount_usd_minor")
                        if pv is not None and cv is None and ncf and ec and ncf.out.get("amount_usd_minor") is not None and ec.out.get("amount_usd_minor") is not None:
                            if pv + ncf.out["amount_usd_minor"] == ec.out["amount_usd_minor"]:
                                cur_beg.repair("amount_usd_minor", cur_beg.raw["amount_usd_minor"], pv, "prev END_CASH + NET_CF", "null_na_tbd_nan_inf")
                                cur_beg.out["amount_usd_minor"] = pv
                                cur_beg.out["_bad"].discard("amount_usd_minor")

    # Quarantine any row that has unparsed amounts, OR had fiscal_period_strings repaired while its equation disagrees
    for m, cmap in by_m.items():
        for lhs, rhs in eqs:
            terms = list(lhs) + [(rhs, -1)]
            if all(c2 in cmap and cmap[c2].out.get("amount_usd_minor") is not None for c2, _ in terms):
                cur_sum = sum(s * cmap[c2].out["amount_usd_minor"] for c2, s in terms)
                if cur_sum != 0:
                    for c2, _ in terms:
                        r = cmap[c2]
                        if "month" in r.repairs or r.out["_paren"]:
                            r.q("statement_equation_mismatch")

    for r in res:
        if r.quarantine is None and r.out["_bad"]:
            r.q("null_na_tbd_nan_inf")


def _solve_trial_balance(res: list[RowResult], groups: dict, ambig_groups: dict):
    for (m, c), good in list(ambig_groups.items()):
        passing = []
        for cand in good:
            o = cand.out
            if not o["_bad"] and o["opening_balance_usd_minor"] + o["debit_usd_minor"] - o["credit_usd_minor"] == o["closing_balance_usd_minor"]:
                passing.append(cand)
        if len(passing) == 1:
            keep = passing[0]
            for x in groups[(m, c)]:
                if x is not keep:
                    x.q("duplicate_row")
        else:
            for x in groups[(m, c)]:
                x.q("near_duplicate_conflict")

    # Map (month, account_code) -> surviving RowResult for cross-month chain check
    by_mc = {}
    for (m, c), g in groups.items():
        active = [x for x in g if x.quarantine is None]
        if len(active) == 1:
            by_mc[(m, c)] = active[0]

    cols = ("opening_balance_usd_minor", "debit_usd_minor", "credit_usd_minor", "closing_balance_usd_minor")
    for r in res:
        if r.quarantine:
            continue
        o = r.out
        miss = [f for f in cols if o.get(f) is None]
        if len(miss) == 1:
            f = miss[0]
            op, dr, cr, cl = (o.get(k) for k in cols)
            sol = {
                "opening_balance_usd_minor": lambda: cl - dr + cr,
                "debit_usd_minor": lambda: cl - op + cr,
                "credit_usd_minor": lambda: op + dr - cl,
                "closing_balance_usd_minor": lambda: op + dr - cr,
            }[f]()
            # Only solve debit/credit if non-negative
            if f in TB_NON_NEG_COLS and sol < 0:
                r.q("null_na_tbd_nan_inf")
                continue
            r.repair(f, r.raw[f], sol, "tb-roll(op+dr-cr=cl)", "null_na_tbd_nan_inf")
            o[f] = sol
            o["_bad"].discard(f)
        elif len(miss) == 0:
            op, dr, cr, cl = (o[k] for k in cols)
            diff = op + dr - cr - cl
            if diff != 0:
                signs = {"opening_balance_usd_minor": 1, "debit_usd_minor": 1, "credit_usd_minor": -1, "closing_balance_usd_minor": -1}
                flips = [(f, -o[f]) for f, s in signs.items() if diff - 2 * s * o[f] == 0 and not (f in TB_NON_NEG_COLS and -o[f] < 0)]
                if len(flips) == 1:
                    f, new_v = flips[0]
                    r.repair(f, r.raw[f], new_v, "sign-flip(tb-roll)", "sign_reversal")
                    o[f] = new_v
                elif any(c in r.repairs for c in cols):
                    r.q("tb_roll_mismatch")
        if o["_bad"]:
            r.q("null_na_tbd_nan_inf")
