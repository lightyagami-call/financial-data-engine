"""M3 — score the financial statement validators (P&L, balance sheet, cash flow, trial balance) against the finance-factory answer key.

    python -m benchmarks.factory_statements <dataset_dir> [statement ...]
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from benchmarks.factory_tables import rd
from src.fde.tables.statements import STMT_SPECS, canon_stmt, read_statement_xlsx, validate_statement

STATEMENTS = ["pnl_statement", "balance_sheet", "cash_flow", "trial_balance"]


def score(d: Path, name: str, use_xlsx: bool = False):
    sp = STMT_SPECS[name]
    code_col = sp["code"]
    raw_path = d / f"raw_{name}.{'xlsx' if use_xlsx else 'csv'}"
    raw = read_statement_xlsx(raw_path) if use_xlsx else rd(raw_path)
    tr = rd(d / f"truth_{name}.csv")
    cl = {r["row_uid"]: r for r in rd(d / f"clean_{name}.csv")}

    t0 = time.perf_counter()
    res = validate_statement(name, raw)
    secs = time.perf_counter() - t0

    cols = [c for c in cl[next(iter(cl))] if c != "row_uid"]
    kf = lambda r: (canon_stmt(r["month"]), canon_stmt(r[code_col]))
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
                if c in f:
                    f[c] = str(v)
            posted[k].append((x.decision, f))

    ko = {}
    for k, c in clean_by_key.items():
        rows = posted.get(k, [])
        if not rows:
            ko[k] = "quarantined"
        elif len(rows) > 1:
            ko[k] = "double_post"
        else:
            dec, f = rows[0]
            same = all(f.get(c2) == c[c2] for c2 in cols if c2 in c)
            ko[k] = ("accepted" if dec == "accepted" else "repaired_ok") if same else ("repaired_wrong" if dec == "repaired" else "silent")

    dirty_key = defaultdict(bool)
    for r, t in zip(rd(d / f"raw_{name}.csv"), tr):
        if t["is_dirty"] == "1" and t["duplicate_of_row_id"] in ("", "None", "null") and key_of_uid.get(r["row_uid"]):
            dirty_key[key_of_uid[r["row_uid"]]] = True

    per = defaultdict(Counter)
    ex = []
    res_by_uid = {r["row_uid"]: x for r, x in zip(raw, res)}
    for r, t in zip(rd(d / f"raw_{name}.csv"), tr):
        if t["is_dirty"] != "1":
            continue
        x = res_by_uid.get(r["row_uid"])
        k = key_of_uid.get(r["row_uid"])
        o = ko.get(k, "no-key")
        if t["duplicate_of_row_id"] not in ("", "None", "null") and x is not None:
            o = "dropped" if x.decision == "quarantined" else ("survivor_ok" if o in ("accepted", "repaired_ok") else o)
        for b in (json.loads(t["bug_types"]) or ["?"]):
            per[b][o] += 1
        if o in ("silent", "repaired_wrong", "double_post") and "undetectable_by_rule" not in t["bug_types"] and len(ex) < 4:
            c = clean_by_key.get(k, {})
            ex.append((json.loads(t["bug_types"]), o, x.decision if x else None, {f: (r.get(f), c.get(f)) for f in cols if f in c and r.get(f) != c.get(f)}))

    kc = Counter(ko.values())
    fp = sum(1 for k, o in ko.items() if o == "quarantined" and not dirty_key[k])
    return {
        "statement": name,
        "format": "xlsx" if use_xlsx else "csv",
        "rows": len(raw),
        "keys": len(clean_by_key),
        "seconds": round(secs, 3),
        "outcomes": dict(kc),
        "false_positive_keys": fp,
        "by_bug": {b: dict(c) for b, c in per.items()},
    }, ex


def main(dir_: str, only=None):
    d = Path(dir_)
    out = {}
    for name in (only or STATEMENTS):
        for use_xlsx in ([False, True] if (d / f"raw_{name}.xlsx").exists() else [False]):
            s, ex = score(d, name, use_xlsx=use_xlsx)
            tag = f"{name} ({s['format']})"
            out[tag] = s
            k = s["outcomes"]
            und = s["by_bug"].get("undetectable_by_rule", {}).get("silent", 0)
            print(
                f"\n=== {tag}: {s['rows']:,} rows -> {s['keys']:,} keys in {s['seconds']}s | correct as-is {k.get('accepted',0):,} | repaired ok {k.get('repaired_ok',0):,} | "
                f"quarantined {k.get('quarantined',0):,} | REPAIRED WRONG {k.get('repaired_wrong',0)} | DOUBLE-POST {k.get('double_post',0)} | "
                f"SILENT {k.get('silent',0)} (undetectable-labelled: {und}) | clean-key false positives {s['false_positive_keys']}"
            )
            for e in ex:
                print("   unexpected:", e)
    json.dump(out, open("benchmarks/factory_statements_results.json", "w"), indent=2)
    return out


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:] or None)
