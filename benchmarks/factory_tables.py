"""M2 — score the flat-table validators (invoices, payments, credit notes, MRR panel, budget plan) against the finance-factory answer key.

    python -m benchmarks.factory_tables <dataset_dir> [table ...]       (tune folders; the HOLDOUT is run once after the rules are frozen)

Books are judged per BUSINESS KEY: exactly one posted row, whose content equals the clean row. Rows labelled undetectable_by_rule are reported
(the engine is expected to miss many). Clean keys quarantined with no dirty row in sight are FALSE POSITIVES.
"""
from __future__ import annotations
import csv, io, json, re, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from src.fde.tables.factory import validate_table, SPECS, canon
from src.fde.tables.gl import cell_minor

from src.fde.tables.core import read_text_robust

csv.field_size_limit(10**9)
TABLES = ["invoices", "payments", "credit_notes", "mrr_panel", "budget_plan"]
_CUST_NUM = re.compile(r"^CUST-(\d+)$")


def rd(p):
    raw = read_text_robust(p); first = raw.split("\n", 1)[0]
    d = ";" if first.count(";") > first.count(",") else ","
    return list(csv.DictReader(io.StringIO(raw, newline=""), delimiter=d))


def _dense_customers(mrr_rows) -> set[str]:
    cnt = Counter(canon(r["customer_id"]) for r in mrr_rows)
    numbered = []
    other = set()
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
    best = max(clusters, key=len)
    return {c for _, c in best} | other


def masters(d):
    mrr = rd(d / "raw_mrr_panel.csv"); inv = rd(d / "raw_invoices.csv")
    pay = rd(d / "raw_payments.csv") if (d / "raw_payments.csv").exists() else []
    inv_info = {}
    ambig_inv = set()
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
    cn = rd(d / "raw_credit_notes.csv") if (d / "raw_credit_notes.csv").exists() else []
    pay_sums = defaultdict(int)
    for r in pay:
        if str(r.get("status", "")).strip().upper() in ("SUCCEEDED", "PAID"):
            amt, _ = cell_minor(r.get("amount_minor", ""))
            if amt is not None and amt > 0:
                pay_sums[canon(r["invoice_id"])] += amt
    cn_invoices = {canon(r["invoice_id"]) for r in cn}
    return {
        "customers": _dense_customers(mrr),
        "invoices": {canon(r["invoice_id"]) for r in inv},
        "invoice_info": inv_info,
        "pay_sums": dict(pay_sums) if pay else None,
        "cn_invoices": cn_invoices,
    }


def score(d, name, M, fx):
    sp = SPECS[name]
    raw, tr = rd(d / f"raw_{name}.csv"), rd(d / f"truth_{name}.csv"); cl = {r["row_uid"]: r for r in rd(d / f"clean_{name}.csv")}
    t0 = time.perf_counter(); res = validate_table(name, raw, fx, M); secs = time.perf_counter() - t0
    cols = [c for c in raw[0] if c != "row_uid"]
    kf = lambda r: tuple(canon(r[k]) for k in sp["key"])
    key_of_uid = {u: kf(c) for u, c in cl.items()}
    clean_by_key = {k: cl[u] for u, k in key_of_uid.items()}
    for t in tr:
        if t["duplicate_of_row_id"] not in ("", "None", "null") and t["duplicate_of_row_id"] in key_of_uid:
            key_of_uid[t["row_uid"]] = key_of_uid[t["duplicate_of_row_id"]]
    posted = defaultdict(list)
    for r, x in zip(raw, res):
        k = key_of_uid.get(r["row_uid"])
        if k and x.decision != "quarantined":
            f = dict(r)
            for c, v in x.out.items():
                if c in f: f[c] = str(v)
            posted[k].append((x.decision, f))
    ko = {}
    for k, c in clean_by_key.items():
        rows = posted.get(k, [])
        if not rows: ko[k] = "quarantined"
        elif len(rows) > 1: ko[k] = "double_post"
        else:
            dec, f = rows[0]; same = all(f.get(c2) == c[c2] for c2 in cols if c2 in c)
            ko[k] = ("accepted" if dec == "accepted" else "repaired_ok") if same else ("repaired_wrong" if dec == "repaired" else "silent")
    dirty_key = defaultdict(bool)
    for r, t in zip(raw, tr):
        if t["is_dirty"] == "1" and t["duplicate_of_row_id"] in ("", "None", "null") and key_of_uid.get(r["row_uid"]): dirty_key[key_of_uid[r["row_uid"]]] = True
    per = defaultdict(Counter); ex = []
    for r, t, x in zip(raw, tr, res):
        if t["is_dirty"] != "1": continue
        k = key_of_uid.get(r["row_uid"]); o = ko.get(k, "no-key")
        if t["duplicate_of_row_id"] not in ("", "None", "null"):
            o = "dropped" if x.decision == "quarantined" else ("survivor_ok" if o in ("accepted", "repaired_ok") else o)
        for b in (json.loads(t["bug_types"]) or ["?"]): per[b][o] += 1
        if o in ("silent", "repaired_wrong", "double_post") and "undetectable_by_rule" not in t["bug_types"] and len(ex) < 4:
            c = clean_by_key.get(k, {}); ex.append((json.loads(t["bug_types"]), o, x.decision, {f: (r.get(f), c.get(f)) for f in cols if f in c and r.get(f) != c.get(f)}))
    kc = Counter(ko.values())
    fp = sum(1 for k, o in ko.items() if o == "quarantined" and not dirty_key[k])
    return {"table": name, "rows": len(raw), "keys": len(clean_by_key), "seconds": round(secs, 2), "outcomes": dict(kc), "false_positive_keys": fp,
            "by_bug": {b: dict(c) for b, c in per.items()}}, ex


def main(dir_, only=None):
    d = Path(dir_); M = masters(d)
    fx = {(r["month"], r["currency"]): r["rate_to_usd"] for r in rd(next(d.glob("fx_rates*.csv")))}
    out = {}
    for name in (only or TABLES):
        s, ex = score(d, name, M, fx); out[name] = s; k = s["outcomes"]
        und = s["by_bug"].get("undetectable_by_rule", {}).get("silent", 0)
        print(f"\n=== {name}: {s['rows']:,} rows -> {s['keys']:,} keys in {s['seconds']}s | correct as-is {k.get('accepted',0):,} | repaired ok {k.get('repaired_ok',0):,} | "
              f"quarantined {k.get('quarantined',0):,} | REPAIRED WRONG {k.get('repaired_wrong',0)} | DOUBLE-POST {k.get('double_post',0)} | "
              f"SILENT {k.get('silent',0)} (undetectable-labelled: {und}) | clean-key false positives {s['false_positive_keys']}")
        for e in ex: print("   unexpected:", e)
    json.dump(out, open("benchmarks/factory_tables_results.json", "w"), indent=2)
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:] or None)
