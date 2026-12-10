"""Score the flat-table validators against the sandbox v2 answer keys (truth_*.csv).

    python -m benchmarks.sandbox_v2 /path/to/sandbox_dir [--limit N]

Per bug type:  n | detected | quarantined | repaired correctly | repaired WRONG | silent (accepted unchanged)
Silent corruption = dirty rows accepted unchanged  +  repairs that disagree with the answer key.   Target: 0.
Provenance of this data: synthetic.  A pass here never counts as 'real data tested'.
"""
from __future__ import annotations

import argparse, json, time
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from src.fde.tables.core import read_csv
from src.fde.tables.invoices import validate_invoices
from src.fde.tables.fpna import validate_fpna
from src.fde.tables.saas import validate_saas

FIELD = {
    "invoices": {"dirty_currency_str": "total_amount", "mixed_date_fmt": "invoice_date", "arithmetic_tieout_break": "total_amount"},
    "fpna_budget": {"dirty_currency_str": "actual_amount", "mixed_date_fmt": "fiscal_month", "expense_sign_reversal": "actual_amount",
                    "nan_budget_amount": "budget_amount", "variance_formula_break": "variance_reported"},
    "saas_panel": {"dirty_currency_str": "cac", "mixed_date_fmt": "cohort_month", "segment_casing_drift": "segment", "arr_10x_mismatch": "arr",
                   "mrr_waterfall_chain_break": "closing_mrr", "negative_closing_mrr": "closing_mrr", "div_zero_ltv_inf": "ltv"},
}


def same(a, b) -> bool:
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.006")
    except Exception:
        return str(a).strip() == str(b).strip()


def score(name, raw, truth, results):
    assert len(raw) == len(truth) == len(results), (len(raw), len(truth), len(results))
    per = defaultdict(Counter); clean = Counter()
    fp_examples, miss_examples, wrong_examples = [], [], []
    for r, t in zip(results, truth):
        if t["is_dirty"] != "1":
            clean[r.decision] += 1
            if r.decision != "accepted" and len(fp_examples) < 6:
                fp_examples.append((r.idx, r.decision, r.flags[:2], {k: r.raw.get(k) for k in list(r.raw)[:3]}))
            continue
        bt = t["bug_type"]; c = per[bt]; c["n"] += 1
        if r.decision != "accepted":
            c["detected"] += 1
        if r.decision == "quarantined":
            c["quarantined"] += 1
        elif r.decision == "repaired":
            f = FIELD[name].get(bt)
            ok = f in r.repairs and same(r.repairs[f][1], t["clean_value"])
            c["repaired_ok" if ok else "repaired_wrong"] += 1
            if not ok and len(wrong_examples) < 6:
                wrong_examples.append((bt, r.repairs, t["clean_value"]))
        elif FIELD[name].get(bt) and same(r.raw.get(FIELD[name][bt], ""), t["clean_value"]):
            c["noop"] += 1                      # labelled dirty, but the raw value already equals the clean value: nothing to corrupt
        else:
            c["silent"] += 1
            if len(miss_examples) < 6:
                miss_examples.append((bt, r.idx, {k: r.raw[k] for k in list(r.raw)[:8]}, t["clean_value"]))
    return per, clean, fp_examples, miss_examples, wrong_examples


def render(name, per, clean, secs, n):
    print(f"\n=== {name}  ({n:,} rows, {secs:.2f}s, {n/secs:,.0f} rows/s)")
    print(f"{'bug type':<28}{'n':>6}{'detected':>10}{'quarant.':>9}{'repair ok':>10}{'repair BAD':>11}{'SILENT':>8}{'no-op':>7}")
    tot = Counter()
    for bt, c in sorted(per.items()):
        print(f"{bt:<28}{c['n']:>6}{c['detected']/max(c['n']-c['noop'],1):>10.1%}{c['quarantined']:>9}{c['repaired_ok']:>10}{c['repaired_wrong']:>11}{c['silent']:>8}{c['noop']:>7}")
        tot.update(c)
    nclean = sum(clean.values())
    print(f"{'DIRTY total':<28}{tot['n']:>6}{tot['detected']/max(tot['n']-tot['noop'],1):>10.1%}{tot['quarantined']:>9}{tot['repaired_ok']:>10}{tot['repaired_wrong']:>11}{tot['silent']:>8}{tot['noop']:>7}")
    print(f"clean rows {nclean:,}: accepted untouched {clean['accepted']:,} | FALSE quarantine {clean['quarantined']:,} | false repair {clean['repaired']:,}")
    return {"rows": n, "seconds": round(secs, 2), "dirty": dict(tot), "clean": dict(clean),
            "silent_corruption": tot["silent"] + tot["repaired_wrong"], "by_bug": {k: dict(v) for k, v in per.items()}}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("dir"); ap.add_argument("--limit", type=int); ap.add_argument("--out", default="benchmarks/sandbox_v2_results.json")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args(); d = Path(a.dir); res = {}
    L = lambda rows: rows[: a.limit] if a.limit else rows
    inv_raw, inv_t = L(read_csv(d / "raw_invoices.csv")), L(read_csv(d / "truth_invoices.csv"))
    fp_raw, fp_t = L(read_csv(d / "raw_fpna_budget.csv")), L(read_csv(d / "truth_fpna_budget.csv"))
    sa_raw, sa_t = L(read_csv(d / "raw_saas_panel.csv")), L(read_csv(d / "truth_saas_panel.csv"))
    master = {r["customer_id"] for r in read_csv(d / "raw_saas_panel.csv") if r["customer_id"].startswith("CUST-") and len(r["customer_id"]) == 10}
    jobs = [("invoices", inv_raw, inv_t, lambda r: validate_invoices(r, master)), ("fpna_budget", fp_raw, fp_t, validate_fpna), ("saas_panel", sa_raw, sa_t, validate_saas)]
    for name, raw, truth, fn in jobs:
        t0 = time.perf_counter(); results = fn(raw); secs = time.perf_counter() - t0
        per, clean, fpx, mx, wx = score(name, raw, truth, results)
        res[name] = render(name, per, clean, secs, len(raw))
        if a.verbose:
            for lab, ex in (("FALSE POSITIVES", fpx), ("MISSED", mx), ("WRONG REPAIRS", wx)):
                if ex: print(f"  -- {lab}:"); [print("    ", e) for e in ex]
    res["total_silent_corruption"] = sum(v["silent_corruption"] for v in res.values() if isinstance(v, dict))
    Path(a.out).write_text(json.dumps(res, indent=2, default=str))
    print(f"\nTOTAL SILENT CORRUPTION: {res['total_silent_corruption']}")


if __name__ == "__main__":
    main()
