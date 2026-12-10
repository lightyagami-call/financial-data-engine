"""Production runner for finance-factory tables (NO answer keys required).

Reads ONLY raw_* files (.csv / .xlsx) + fx_rates*.csv and writes a structured output directory:
  <out_dir>/
    posted/<table>.csv         accepted + repaired rows (clean values applied)
    quarantined/<table>.csv    rejected rows + quarantine_reason, all_flags, attempted_repairs, source_row_idx
    repairs/<table>_repairs.csv  per-cell repair audit trail (old -> new, method, flag)
    ties_report.json           blind cross-phase tie checks on posted outputs
    manifest.json              run summary, counts, and top quarantine reasons

Usage:
    python -m src.fde.tables.export <raw_dir> <out_dir>
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

from src.fde.tables.auditor import audit_table
from src.fde.tables.core import ENCODING_FALLBACKS, RowResult, read_text_robust
from src.fde.tables.factory import SPECS as M2_SPECS, canon, validate_table
from src.fde.tables.gl import cell_minor, validate_gl
from src.fde.tables.statements import STMT_SPECS, canon_stmt, read_statement_xlsx, validate_statement

csv.field_size_limit(10**9)
M2_TABLES = ["invoices", "payments", "credit_notes", "mrr_panel", "budget_plan"]
M3_STATEMENTS = ["pnl_statement", "balance_sheet", "cash_flow", "trial_balance"]
_CUST_NUM = re.compile(r"^CUST-(\d+)$")


def _read_csv_auto(path: Path) -> list[dict]:
    raw = read_text_robust(path)
    first = raw.split("\n", 1)[0]
    delim = ";" if first.count(";") > first.count(",") else ","
    return list(csv.DictReader(io.StringIO(raw, newline=""), delimiter=delim))


def _dense_customers(mrr_rows: list[dict]) -> set[str]:
    cnt = Counter(canon(r["customer_id"]) for r in mrr_rows)
    numbered, other = [], set()
    for c in cnt:
        m = _CUST_NUM.match(c)
        if m:
            numbered.append((int(m.group(1)), c))
        elif cnt[c] >= 3:
            other.add(c)
    if not numbered:
        return {c for c, n in cnt.items() if n >= 3}
    numbered.sort()
    clusters, cur = [], [numbered[0]]
    for num, c in numbered[1:]:
        if num - cur[-1][0] <= 50:
            cur.append((num, c))
        else:
            clusters.append(cur)
            cur = [(num, c)]
    clusters.append(cur)
    return {c for _, c in max(clusters, key=len)} | other


def _build_masters_from_raw(raw_dir: Path) -> dict:
    mrr = _read_csv_auto(raw_dir / "raw_mrr_panel.csv") if (raw_dir / "raw_mrr_panel.csv").exists() else []
    inv = _read_csv_auto(raw_dir / "raw_invoices.csv") if (raw_dir / "raw_invoices.csv").exists() else []
    pay = _read_csv_auto(raw_dir / "raw_payments.csv") if (raw_dir / "raw_payments.csv").exists() else []
    cn = _read_csv_auto(raw_dir / "raw_credit_notes.csv") if (raw_dir / "raw_credit_notes.csv").exists() else []

    inv_info, ambig_inv = {}, set()
    for r in inv:
        iid = canon(r["invoice_id"])
        tot, _ = cell_minor(r.get("total_minor", ""))
        if tot is None or tot < 0:
            continue
        val = (canon(r["customer_id"]), str(r.get("currency", "")).strip().upper(), tot)
        if iid in inv_info and inv_info[iid] != val:
            ambig_inv.add(iid)
        else:
            inv_info[iid] = val
    for iid in ambig_inv:
        inv_info.pop(iid, None)

    pay_sums = defaultdict(int)
    for r in pay:
        if str(r.get("status", "")).strip().upper() in ("SUCCEEDED", "PAID"):
            amt, _ = cell_minor(r.get("amount_minor", ""))
            if amt is not None and amt > 0:
                pay_sums[canon(r["invoice_id"])] += amt

    return {
        "customers": _dense_customers(mrr) if mrr else None,
        "invoices": {canon(r["invoice_id"]) for r in inv} if inv else None,
        "invoice_info": inv_info,
        "pay_sums": dict(pay_sums) if pay else None,
        "cn_invoices": {canon(r["invoice_id"]) for r in cn},
    }


def _write_table_outputs(name: str, raw: list[dict], results: list[RowResult], out_dir: Path) -> tuple[list[dict], dict]:
    cols = list(raw[0].keys()) if raw else []
    posted_rows: list[dict] = []
    q_rows: list[dict] = []
    repair_rows: list[dict] = []
    q_reasons: Counter = Counter()
    dec_counts: Counter = Counter()
    posted_pos: list[int] = []

    for pos, (r, x) in enumerate(zip(raw, results)):
        dec_counts[x.decision] += 1
        uid = r.get("row_uid", str(x.idx))
        for field, (old, new, how) in x.repairs.items():
            repair_rows.append({
                "row_uid": uid,
                "source_row_idx": x.idx,
                "decision": x.decision,
                "field": field,
                "old_value": old,
                "new_value": new,
                "method": how,
                "all_flags": json.dumps(x.flags),
            })
        if x.decision == "quarantined":
            q_reasons[x.quarantine or "unknown"] += 1
            q_row = {
                "source_row_idx": x.idx,
                "quarantine_reason": x.quarantine or "unknown",
                "all_flags": json.dumps(x.flags),
                "attempted_repairs": json.dumps({k: {"old": v[0], "new": v[1], "method": v[2]} for k, v in x.repairs.items()}),
            }
            for c in cols:
                q_row[c] = r.get(c, "")
            q_rows.append(q_row)
        else:
            p_row = dict(r)
            for c, v in x.out.items():
                if c in p_row:
                    p_row[c] = str(v)
            posted_rows.append(p_row)
            posted_pos.append(pos)

    # Independent audit gate: rows without positive evidence never reach posted/
    held, audit_rep = audit_table(raw, results, dict(zip(posted_pos, posted_rows)))
    review_rows = [
        {"source_row_idx": results[pos].idx, "audit_reasons": json.dumps(held[pos]),
         "engine_decision": results[pos].decision, **posted_rows[k]}
        for k, pos in enumerate(posted_pos) if pos in held
    ]
    posted_rows = [row for k, row in enumerate(posted_rows) if posted_pos[k] not in held]
    rv_path = out_dir / "review" / f"{name}.csv"
    with open(rv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source_row_idx", "audit_reasons", "engine_decision"] + cols)
        w.writeheader()
        w.writerows(review_rows)

    # Write posted CSV
    p_path = out_dir / "posted" / f"{name}.csv"
    with open(p_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(posted_rows)

    # Write quarantined CSV (always create with headers for consistent downstream schema)
    q_cols = ["source_row_idx", "quarantine_reason", "all_flags", "attempted_repairs"] + cols
    q_path = out_dir / "quarantined" / f"{name}.csv"
    with open(q_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=q_cols)
        w.writeheader()
        w.writerows(q_rows)

    # Write repairs audit CSV
    r_cols = ["row_uid", "source_row_idx", "decision", "field", "old_value", "new_value", "method", "all_flags"]
    r_path = out_dir / "repairs" / f"{name}_repairs.csv"
    with open(r_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=r_cols)
        w.writeheader()
        w.writerows(repair_rows)

    qcells = set()
    for r, x in zip(raw, results):
        if x.decision == "quarantined":
            m = (r.get("month") or r.get("posting_date") or r.get("credit_note_date") or "")[:7]
            qcells.add((m, canon_stmt(r.get("account_code") or r.get("line_code") or "")))
            qcells.add((m, ""))
    summary = {
        "_qcells": qcells,
        "total_rows": len(raw),
        "accepted": dec_counts.get("accepted", 0),
        "repaired": dec_counts.get("repaired", 0),
        "quarantined": dec_counts.get("quarantined", 0),
        "repair_cells": len(repair_rows),
        "top_quarantine_reasons": dict(q_reasons.most_common(10)),
        "audit_review": len(review_rows),
        "posted": len(posted_rows),
        "audit": audit_rep,
    }
    return posted_rows, summary


def _compute_blind_ties(posted: dict[str, list[dict]]) -> dict:
    ties = {}

    def _rec(name: str, diffs: list[int], total_checks: int):
        max_abs = max((abs(d_) for d_ in diffs), default=0)
        fails = sum(1 for d_ in diffs if d_ != 0)
        ties[name] = {"checks": total_checks, "exact_matches": total_checks - fails, "fails": fails, "max_abs_diff_minor": max_abs}

    pnl = posted.get("pnl_statement", [])
    bs = posted.get("balance_sheet", [])
    cf = posted.get("cash_flow", [])
    tb = posted.get("trial_balance", [])
    mrr = posted.get("mrr_panel", [])
    cn = posted.get("credit_notes", [])
    bp = posted.get("budget_plan", [])
    gl = posted.get("gl_journals")

    pnl_m, bs_m, cf_m, tb_m, bp_m = defaultdict(dict), defaultdict(dict), defaultdict(dict), defaultdict(dict), defaultdict(dict)
    for r in pnl: pnl_m[r["month"]][canon_stmt(r["account_code"])] = int(r["amount_usd_minor"])
    for r in bs: bs_m[r["month"]][canon_stmt(r["account_code"])] = int(r["amount_usd_minor"])
    for r in cf: cf_m[r["month"]][canon_stmt(r["line_code"])] = int(r["amount_usd_minor"])
    for r in tb: tb_m[r["month"]][canon_stmt(r["account_code"])] = r
    for r in bp: bp_m[r["month"]][r["account_code"]] = int(r["actual_usd_minor"])

    months = sorted(pnl_m.keys())
    if pnl and cf:
        _rec("pnl_ni_eq_cf_ni", [pnl_m[m]["NI"] - cf_m[m]["NI"] for m in months if "NI" in pnl_m[m] and "NI" in cf_m[m]], len(months))
        _rec("pnl_depr_eq_cf_depr", [pnl_m[m]["6500"] - cf_m[m]["DEPR"] for m in months if "6500" in pnl_m[m] and "DEPR" in cf_m[m]], len(months))
    if bs and cf:
        _rec("bs_cash_eq_cf_end_cash", [bs_m[m]["1000"] - cf_m[m]["END_CASH"] for m in months if "1000" in bs_m[m] and "END_CASH" in cf_m[m]], len(months))
    if tb and bs:
        diffs = []
        for m in months:
            for ac in ("1000", "1100", "1500"):
                if ac in tb_m[m] and ac in bs_m[m]:
                    diffs.append(int(tb_m[m][ac]["closing_balance_usd_minor"]) - bs_m[m][ac])
            for ac in ("2000", "2100", "3000"):
                if ac in tb_m[m] and ac in bs_m[m]:
                    diffs.append(-int(tb_m[m][ac]["closing_balance_usd_minor"]) - bs_m[m][ac])
        _rec("tb_closing_eq_bs", diffs, len(months) * 6)
    if tb and pnl:
        diffs = []
        for m in months:
            if "4000" in tb_m[m] and "4000" in pnl_m[m]:
                diffs.append(int(tb_m[m]["4000"]["credit_usd_minor"]) - int(tb_m[m]["4000"]["debit_usd_minor"]) - pnl_m[m]["4000"])
            for ac in ("5000", "6000", "6100", "6200", "6500"):
                if ac in tb_m[m] and ac in pnl_m[m]:
                    diffs.append(int(tb_m[m][ac]["debit_usd_minor"]) - int(tb_m[m][ac]["credit_usd_minor"]) - pnl_m[m][ac])
        _rec("tb_movement_eq_pnl", diffs, len(months) * 6)
    if bp and pnl:
        diffs = [val - pnl_m[m][ac] for m, acs in bp_m.items() for ac, val in acs.items() if ac in pnl_m[m]]
        _rec("budget_actuals_eq_pnl", diffs, sum(len(acs) for acs in bp_m.values()))
    if mrr and pnl:
        mrr_rev = defaultdict(int)
        for r in mrr: mrr_rev[r["month"]] += int(r["mrr_usd_minor"])
        cn_sub = defaultdict(int)
        for r in cn: cn_sub[r["credit_note_date"][:7]] += int(r["subtotal_usd_minor"])
        _rec("mrr_minus_cn_eq_pnl_rev", [mrr_rev[m] - cn_sub[m] - pnl_m[m]["4000"] for m in months if "4000" in pnl_m[m]], len(months))
    if gl is not None and tb:
        gl_dr, gl_cr = defaultdict(int), defaultdict(int)
        for r in gl:
            m, ac = r["posting_date"][:7], r["account_code"]
            gl_dr[(m, ac)] += int(r["debit_usd_minor"])
            gl_cr[(m, ac)] += int(r["credit_usd_minor"])
        diffs = []
        for m in months:
            for ac, row in tb_m[m].items():
                diffs.append(gl_dr[(m, ac)] - int(row["debit_usd_minor"]))
                diffs.append(gl_cr[(m, ac)] - int(row["credit_usd_minor"]))
        _rec("gl_eq_tb_debit_credit", diffs, len(diffs))
    return ties


def _tie_gate(posted: dict[str, list[dict]], qcells: dict[str, set], od_path: Path, tables_summary: dict) -> dict:
    """Auditor stage 2: a failed cross-table tie is evidence that one side is wrong.
    Single-cell ties: both contributing rows (both posted, values differ) are held.
    Aggregate ties (mrr/credit notes vs P&L, GL vs TB): held only if no contributing row was
    quarantined in that cell (otherwise the gap is already explained by quarantine)."""
    P = lambda t: posted.get(t, [])
    hold: dict[str, dict[str, list[str]]] = defaultdict(dict)

    def mark(tbl, row, why):
        hold[tbl].setdefault(row["row_uid"], []).append(why)

    def idx(t, mk, ck, vk):
        d = defaultdict(list)
        for r in P(t):
            d[(r[mk][:7], canon_stmt(r[ck]) if ck else "")].append(r)
        return d

    def amt(rows, k):
        return sum(int(r[k]) for r in rows)

    pnl, bs, cf = idx("pnl_statement", "month", "account_code", None), idx("balance_sheet", "month", "account_code", None), idx("cash_flow", "month", "line_code", None)
    tb, bp = idx("trial_balance", "month", "account_code", None), idx("budget_plan", "month", "account_code", None)
    A = "amount_usd_minor"

    def pair(name, ta, ra_map, ka, fa, tb_, rb_map, kb, fb):
        for m in {k[0] for k in ra_map}:
            if (m, ka) in ra_map and (m, kb) in rb_map:
                a, b = ra_map[(m, ka)], rb_map[(m, kb)]
                if len(a) == 1 and len(b) == 1 and fa(a[0]) != fb(b[0]):
                    mark(ta, a[0], f"audit_tie_break:{name}:{m}")
                    mark(tb_, b[0], f"audit_tie_break:{name}:{m}")

    g = lambda k: (lambda r: int(r[k]))
    pair("pnl_ni_eq_cf_ni", "pnl_statement", pnl, "NI", g(A), "cash_flow", cf, "NI", g(A))
    pair("pnl_depr_eq_cf_depr", "pnl_statement", pnl, "6500", g(A), "cash_flow", cf, "DEPR", g(A))
    pair("bs_cash_eq_cf_end_cash", "balance_sheet", bs, "1000", g(A), "cash_flow", cf, "END_CASH", g(A))
    for ac in ("1000", "1100", "1500"):
        pair("tb_closing_eq_bs", "trial_balance", tb, ac, g("closing_balance_usd_minor"), "balance_sheet", bs, ac, g(A))
    for ac in ("2000", "2100", "3000"):
        pair("tb_closing_eq_bs", "trial_balance", tb, ac, lambda r: -int(r["closing_balance_usd_minor"]), "balance_sheet", bs, ac, g(A))
    pair("tb_movement_eq_pnl", "trial_balance", tb, "4000", lambda r: int(r["credit_usd_minor"]) - int(r["debit_usd_minor"]), "pnl_statement", pnl, "4000", g(A))
    for ac in ("5000", "6000", "6100", "6200", "6500"):
        pair("tb_movement_eq_pnl", "trial_balance", tb, ac, lambda r: int(r["debit_usd_minor"]) - int(r["credit_usd_minor"]), "pnl_statement", pnl, ac, g(A))
    for (m, ac), brs in bp.items():
        if (m, ac) in pnl and len(brs) == 1 and len(pnl[(m, ac)]) == 1 and int(brs[0]["actual_usd_minor"]) != int(pnl[(m, ac)][0][A]):
            mark("budget_plan", brs[0], f"audit_tie_break:budget_actuals_eq_pnl:{m}")
            mark("pnl_statement", pnl[(m, ac)][0], f"audit_tie_break:budget_actuals_eq_pnl:{m}")

    # aggregate: MRR - credit notes = P&L revenue
    mrr, cn = defaultdict(list), defaultdict(list)
    for r in P("mrr_panel"): mrr[r["month"][:7]].append(r)
    for r in P("credit_notes"): cn[r["credit_note_date"][:7]].append(r)
    for (m, ac), rows in pnl.items():
        if ac == "4000" and len(rows) == 1 and m in mrr:
            if amt(mrr[m], "mrr_usd_minor") - amt(cn.get(m, []), "subtotal_usd_minor") != int(rows[0][A]):
                if not any((m, "") in qcells.get(t, set()) for t in ("mrr_panel", "credit_notes", "pnl_statement")):
                    for r in mrr[m]: mark("mrr_panel", r, f"audit_tie_break:mrr_minus_cn_eq_pnl_rev:{m}")
                    for r in cn.get(m, []): mark("credit_notes", r, f"audit_tie_break:mrr_minus_cn_eq_pnl_rev:{m}")
                    mark("pnl_statement", rows[0], f"audit_tie_break:mrr_minus_cn_eq_pnl_rev:{m}")

    # aggregate: GL debits/credits = TB
    gl = defaultdict(list)
    for r in P("gl_journals"): gl[(r["posting_date"][:7], r["account_code"])].append(r)
    for (m, ac), rows in tb.items():
        if len(rows) != 1: continue
        grs = gl.get((m, ac), [])
        if amt(grs, "debit_usd_minor") != int(rows[0]["debit_usd_minor"]) or amt(grs, "credit_usd_minor") != int(rows[0]["credit_usd_minor"]):
            if not any((m, ac) in qcells.get(t, set()) for t in ("gl_journals", "trial_balance")):
                mark("trial_balance", rows[0], f"audit_tie_break:gl_eq_tb:{m}")
                for r in grs: mark("gl_journals", r, f"audit_tie_break:gl_eq_tb:{m}")

    moved = {}
    for t, h in hold.items():
        keep = [r for r in posted[t] if r["row_uid"] not in h]
        out = [r for r in posted[t] if r["row_uid"] in h]
        cols = list(posted[t][0].keys())
        rv = od_path / "review" / f"{t}.csv"
        with open(rv, newline="", encoding="utf-8") as f:
            existing = list(csv.DictReader(f))
        with open(rv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["source_row_idx", "audit_reasons", "engine_decision"] + cols)
            w.writeheader(); w.writerows(existing)
            w.writerows({"source_row_idx": "", "audit_reasons": json.dumps(h[r["row_uid"]]), "engine_decision": "posted", **r} for r in out)
        with open(od_path / "posted" / f"{t}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(keep)
        posted[t] = keep
        tables_summary[t]["posted"] = len(keep)
        tables_summary[t]["audit_review"] += len(out)
        tables_summary[t]["audit"]["checks"]["tie_break"] = len(out)
        moved[t] = len(out)
    return moved


def run_export(raw_dir: str | Path, out_dir: str | Path, prefer_xlsx: bool = True) -> dict:
    rd_path = Path(raw_dir)
    od_path = Path(out_dir)
    for sub in ("posted", "quarantined", "review", "repairs"):
        (od_path / sub).mkdir(parents=True, exist_ok=True)

    fx_files = list(rd_path.glob("fx_rates*.csv"))
    fx = {(r["month"], r["currency"]): r["rate_to_usd"] for r in _read_csv_auto(fx_files[0])} if fx_files else {}
    masters = _build_masters_from_raw(rd_path)

    posted: dict[str, list[dict]] = {}
    tables_summary: dict[str, dict] = {}
    t_start = time.perf_counter()

    if (rd_path / "raw_gl_journals.csv").exists():
        t0 = time.perf_counter()
        raw = _read_csv_auto(rd_path / "raw_gl_journals.csv")
        res = validate_gl(raw, fx)
        p_rows, summ = _write_table_outputs("gl_journals", raw, res, od_path)
        summ["seconds"] = round(time.perf_counter() - t0, 3)
        summ["source"] = "raw_gl_journals.csv"
        posted["gl_journals"] = p_rows
        tables_summary["gl_journals"] = summ

    for name in M2_TABLES:
        csv_p = rd_path / f"raw_{name}.csv"
        if not csv_p.exists():
            continue
        t0 = time.perf_counter()
        raw = _read_csv_auto(csv_p)
        res = validate_table(name, raw, fx, masters)
        p_rows, summ = _write_table_outputs(name, raw, res, od_path)
        summ["seconds"] = round(time.perf_counter() - t0, 3)
        summ["source"] = csv_p.name
        posted[name] = p_rows
        tables_summary[name] = summ

    for name in M3_STATEMENTS:
        xlsx_p = rd_path / f"raw_{name}.xlsx"
        csv_p = rd_path / f"raw_{name}.csv"
        if prefer_xlsx and xlsx_p.exists():
            src_p = xlsx_p
            raw = read_statement_xlsx(src_p)
        elif csv_p.exists():
            src_p = csv_p
            raw = _read_csv_auto(src_p)
        else:
            continue
        t0 = time.perf_counter()
        res = validate_statement(name, raw)
        p_rows, summ = _write_table_outputs(name, raw, res, od_path)
        summ["seconds"] = round(time.perf_counter() - t0, 3)
        summ["source"] = src_p.name
        posted[name] = p_rows
        tables_summary[name] = summ

    qcells = {t: v.pop("_qcells", set()) for t, v in tables_summary.items()}
    tie_gate = _tie_gate(posted, qcells, od_path, tables_summary)
    ties = _compute_blind_ties(posted)
    (od_path / "ties_report.json").write_text(json.dumps(ties, indent=2), encoding="utf-8")

    manifest = {
        "input_dir": str(rd_path),
        "output_dir": str(od_path),
        "answer_keys_used": False,
        "encoding_fallbacks_cp1252": sorted(ENCODING_FALLBACKS),
        "total_seconds": round(time.perf_counter() - t_start, 3),
        "tables": tables_summary,
        "tie_gate_rows_held": tie_gate,
        "ties_summary": {k: f"{v['exact_matches']}/{v['checks']} exact" for k, v in ties.items()},
    }
    (od_path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python -m src.fde.tables.export <raw_dir> <out_dir>")
        sys.exit(1)
    m = run_export(sys.argv[1], sys.argv[2])
    print(json.dumps(m, indent=2))
