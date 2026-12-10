"""M4 — Cross-phase tie verification (GL -> TB/P&L/BS, MRR - Credit Notes = Revenue, AR rollforward, P&L <-> CF <-> BS <-> TB, Budget Plan -> P&L).

    python -m benchmarks.factory_ties <dataset_dir>

Verifies:
1. Clean-layer identities (exact 0-cent diff across all months).
2. Engine-posted outputs (after M1/M2/M3 validation on raw_* files) against those ties and against the clean layer.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from benchmarks.factory_tables import rd, masters
from src.fde.tables.factory import validate_table, canon
from src.fde.tables.gl import validate_gl
from src.fde.tables.statements import validate_statement, canon_stmt


def _posted_rows(raw, res, key_fn):
    out = []
    for r, x in zip(raw, res):
        if x.decision == "quarantined":
            continue
        f = dict(r)
        for c, v in x.out.items():
            if c in f:
                f[c] = str(v)
        out.append(f)
    return out


def check_ties(d: Path, use_posted: bool = False) -> dict:
    has_gl = (d / "clean_gl_journals.csv").exists()
    fx = {(r["month"], r["currency"]): r["rate_to_usd"] for r in rd(next(d.glob("fx_rates*.csv")))}
    M = masters(d) if use_posted else None

    def load(name, kind="m2"):
        if not use_posted:
            return rd(d / f"clean_{name}.csv")
        raw = rd(d / f"raw_{name}.csv")
        if kind == "gl":
            res = validate_gl(raw, fx)
            return _posted_rows(raw, res, lambda r: (r["journal_id"], r["line_no"]))
        if kind == "m2":
            res = validate_table(name, raw, fx, M)
            return _posted_rows(raw, res, None)
        res = validate_statement(name, raw)
        return _posted_rows(raw, res, None)

    inv = load("invoices", "m2")
    pay = load("payments", "m2")
    cn = load("credit_notes", "m2")
    mrr = load("mrr_panel", "m2")
    bp = load("budget_plan", "m2")
    pnl = load("pnl_statement", "m3")
    bs = load("balance_sheet", "m3")
    cf = load("cash_flow", "m3")
    tb = load("trial_balance", "m3")
    gl = load("gl_journals", "gl") if has_gl else None

    pnl_m = defaultdict(dict)
    for r in pnl: pnl_m[r["month"]][canon_stmt(r["account_code"])] = int(r["amount_usd_minor"])
    bs_m = defaultdict(dict)
    for r in bs: bs_m[r["month"]][canon_stmt(r["account_code"])] = int(r["amount_usd_minor"])
    cf_m = defaultdict(dict)
    for r in cf: cf_m[r["month"]][canon_stmt(r["line_code"])] = int(r["amount_usd_minor"])
    tb_m = defaultdict(dict)
    for r in tb: tb_m[r["month"]][canon_stmt(r["account_code"])] = r
    bp_m = defaultdict(dict)
    for r in bp: bp_m[r["month"]][r["account_code"]] = int(r["actual_usd_minor"])

    months = sorted(pnl_m.keys())
    ties = {}

    def _rec(name, diffs, total_checks):
        max_abs = max((abs(d_) for d_ in diffs), default=0)
        fails = sum(1 for d_ in diffs if d_ != 0)
        ties[name] = {"checks": total_checks, "exact_matches": total_checks - fails, "fails": fails, "max_abs_diff_minor": max_abs}

    # 1. P&L NI == CF NI
    _rec("pnl_ni_eq_cf_ni", [pnl_m[m]["NI"] - cf_m[m]["NI"] for m in months if "NI" in pnl_m[m] and "NI" in cf_m[m]], len(months))
    # 2. P&L 6500 == CF DEPR
    _rec("pnl_depr_eq_cf_depr", [pnl_m[m]["6500"] - cf_m[m]["DEPR"] for m in months if "6500" in pnl_m[m] and "DEPR" in cf_m[m]], len(months))
    # 3. BS Cash (1000) == CF END_CASH
    _rec("bs_cash_eq_cf_end_cash", [bs_m[m]["1000"] - cf_m[m]["END_CASH"] for m in months if "1000" in bs_m[m] and "END_CASH" in cf_m[m]], len(months))

    # 4. TB Closing == BS (6 accounts)
    tb_bs_diffs = []
    for m in months:
        for ac in ("1000", "1100", "1500"):
            if ac in tb_m[m] and ac in bs_m[m]:
                tb_bs_diffs.append(int(tb_m[m][ac]["closing_balance_usd_minor"]) - bs_m[m][ac])
        for ac in ("2000", "2100", "3000"):
            if ac in tb_m[m] and ac in bs_m[m]:
                tb_bs_diffs.append(-int(tb_m[m][ac]["closing_balance_usd_minor"]) - bs_m[m][ac])
    _rec("tb_closing_eq_bs", tb_bs_diffs, len(months) * 6)

    # 5. TB Movement == P&L (6 accounts)
    tb_pnl_diffs = []
    for m in months:
        if "4000" in tb_m[m] and "4000" in pnl_m[m]:
            tb_pnl_diffs.append(int(tb_m[m]["4000"]["credit_usd_minor"]) - int(tb_m[m]["4000"]["debit_usd_minor"]) - pnl_m[m]["4000"])
        for ac in ("5000", "6000", "6100", "6200", "6500"):
            if ac in tb_m[m] and ac in pnl_m[m]:
                tb_pnl_diffs.append(int(tb_m[m][ac]["debit_usd_minor"]) - int(tb_m[m][ac]["credit_usd_minor"]) - pnl_m[m][ac])
    _rec("tb_movement_eq_pnl", tb_pnl_diffs, len(months) * 6)

    # 6. Budget Plan actuals == P&L
    bp_diffs = [val - pnl_m[m][ac] for m, acs in bp_m.items() for ac, val in acs.items() if ac in pnl_m[m]]
    _rec("budget_actuals_eq_pnl", bp_diffs, sum(len(acs) for acs in bp_m.values()))

    # 7. MRR - Credit Notes (subtotal_usd_minor) == P&L 4000
    mrr_rev = defaultdict(int)
    for r in mrr: mrr_rev[r["month"]] += int(r["mrr_usd_minor"])
    cn_sub = defaultdict(int)
    for r in cn: cn_sub[r["credit_note_date"][:7]] += int(r["subtotal_usd_minor"])
    _rec("mrr_minus_cn_eq_pnl_rev", [mrr_rev[m] - cn_sub[m] - pnl_m[m]["4000"] for m in months if "4000" in pnl_m[m]], len(months))

    # 8. AR Rollforward: BS 1100[m] - BS 1100[m-1] == Inv(total_usd) - Pay(amount_usd) - CN(total_usd)
    inv_m = defaultdict(int)
    for r in inv: inv_m[r["invoice_date"][:7]] += int(r["total_usd_minor"])
    pay_m = defaultdict(int)
    for r in pay:
        if r["status"] == "SUCCEEDED": pay_m[r["payment_date"][:7]] += int(r["amount_usd_minor"])
    cn_tot = defaultdict(int)
    for r in cn: cn_tot[r["credit_note_date"][:7]] += int(r["total_usd_minor"])
    ar_diffs = []
    for idx, m in enumerate(months):
        if "1100" not in bs_m[m]:
            continue
        prev_ar = bs_m[months[idx - 1]].get("1100", 0) if idx > 0 else 0
        delta_ar = bs_m[m]["1100"] - prev_ar
        expected_delta = inv_m[m] - pay_m[m] - cn_tot[m]
        ar_diffs.append(delta_ar - expected_delta)
    _rec("ar_rollforward_inv_pay_cn", ar_diffs, len(months))

    # 9. Optional GL -> TB / P&L (when gl_journals is present, e.g. tiny)
    if gl is not None:
        gl_dr = defaultdict(int)
        gl_cr = defaultdict(int)
        for r in gl:
            m = r["posting_date"][:7]
            ac = r["account_code"]
            gl_dr[(m, ac)] += int(r["debit_usd_minor"])
            gl_cr[(m, ac)] += int(r["credit_usd_minor"])
        gl_tb_diffs = []
        for m in months:
            for ac, row in tb_m[m].items():
                gl_tb_diffs.append((gl_dr[(m, ac)] - int(row["debit_usd_minor"])))
                gl_tb_diffs.append((gl_cr[(m, ac)] - int(row["credit_usd_minor"])))
        _rec("gl_eq_tb_debit_credit", gl_tb_diffs, len(gl_tb_diffs))

    return ties


def main(dir_: str):
    d = Path(dir_)
    clean_ties = check_ties(d, use_posted=False)
    posted_ties = check_ties(d, use_posted=True)
    print(f"\n=== M4 Cross-Phase Ties on {d.name} ===")
    print("CLEAN LAYER (architecture calibration):")
    for k, v in clean_ties.items():
        print(f"  {k:28s} | {v['exact_matches']}/{v['checks']} exact | max_diff={v['max_abs_diff_minor']}")
    print("ENGINE-POSTED (from raw_*):")
    for k, v in posted_ties.items():
        print(f"  {k:28s} | {v['exact_matches']}/{v['checks']} exact | max_diff={v['max_abs_diff_minor']:,}")
    out = {"clean": clean_ties, "posted": posted_ties}
    json.dump(out, open("benchmarks/factory_ties_results.json", "w"), indent=2)
    return out


if __name__ == "__main__":
    main(sys.argv[1])
