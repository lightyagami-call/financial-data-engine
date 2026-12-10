"""M1 — score the GL validator against the finance-factory answer key.

    python -m benchmarks.factory_gl <dataset_dir>            (tune folders; the HOLDOUT is run once, after rules are frozen)

Truth is verified by ROW_UID against clean_gl_journals.csv:
  * every accepted / repaired line must equal its clean row in EVERY column, else it is SILENT CORRUPTION (label-independent);
  * accepted duplicates (rows absent from the clean file) are silent corruption (double posting);
  * clean entries that get quarantined are FALSE POSITIVES; clean lines quarantined only because a sibling line is dirty are COLLATERAL (by design).
Rows labelled undetectable_by_rule are reported separately (the engine is expected to miss them).
"""
from __future__ import annotations
import csv, io, json, sys, time
from collections import Counter, defaultdict
from pathlib import Path
from src.fde.tables.gl import validate_gl, canon_jid

from src.fde.tables.core import read_text_robust

csv.field_size_limit(10**9)


def rd(p):
    raw = read_text_robust(p); first = raw.split("\n", 1)[0]
    d = ";" if first.count(";") > first.count(",") else ","
    return list(csv.DictReader(io.StringIO(raw, newline=""), delimiter=d))


def _key(r):
    try:
        return canon_jid(r["journal_id"]), int(str(r["line_no"]).strip())
    except Exception:
        return None


def main(dir_):
    """KEY-LEVEL scoring. Books are judged by what ends up POSTED per (journal, line): exactly one accepted row whose content
    equals the clean row. (Scoring by row_uid wrongly called a correct survivor 'silent' when the generator made the duplicate
    from the CLEAN value and dirtied the original.)"""
    d = Path(dir_)
    raw, tr, cl = rd(d / "raw_gl_journals.csv"), rd(d / "truth_gl_journals.csv"), {r["row_uid"]: r for r in rd(d / "clean_gl_journals.csv")}
    fx = {(r["month"], r["currency"]): r["rate_to_usd"] for r in rd(next(d.glob("fx_rates*.csv")))}
    t0 = time.perf_counter(); res = validate_gl(raw, fx); secs = time.perf_counter() - t0
    assert len(raw) == len(tr) == len(res)
    cols = [c for c in raw[0] if c != "row_uid"]
    key_of_uid = {u: _key(c) for u, c in cl.items()}
    clean_by_key = {k: cl[u] for u, k in key_of_uid.items() if k}
    for t in tr:                                                      # duplicates inherit their original's key
        if t["duplicate_of_row_id"] not in ("", "None", "null") and t["duplicate_of_row_id"] in key_of_uid:
            key_of_uid[t["row_uid"]] = key_of_uid[t["duplicate_of_row_id"]]
    posted = defaultdict(list)
    for r, x in zip(raw, res):
        k = key_of_uid.get(r["row_uid"])
        if k and x.decision != "quarantined":
            final = dict(r)
            for f, v in x.out.items():
                if f in final: final[f] = str(v)
            posted[k].append((x.decision, final, r))
    key_outcome = {}
    for k, c in clean_by_key.items():
        rows = posted.get(k, [])
        if not rows: key_outcome[k] = "quarantined"
        elif len(rows) > 1: key_outcome[k] = "double_post"
        else:
            dec, final, _ = rows[0]
            same = all(final.get(f) == c[f] for f in cols if f in c)
            key_outcome[k] = ("accepted" if dec == "accepted" else "repaired_ok") if same else ("repaired_wrong" if dec == "repaired" else "silent")
    ent_dirty = defaultdict(bool)
    for r, t in zip(raw, tr):
        if t["is_dirty"] == "1" and t["duplicate_of_row_id"] in ("", "None", "null") and key_of_uid.get(r["row_uid"]): ent_dirty[key_of_uid[r["row_uid"]][0]] = True
    per = defaultdict(Counter); tot = Counter(); ex = []
    for r, t, x in zip(raw, tr, res):
        if t["is_dirty"] != "1": continue
        is_dup = t["duplicate_of_row_id"] not in ("", "None", "null"); k = key_of_uid.get(r["row_uid"])
        o = key_outcome.get(k, "no-key")
        if is_dup:
            o = "dropped" if x.decision == "quarantined" else ("survivor_ok" if o in ("accepted", "repaired_ok") else o)
        bugs = json.loads(t["bug_types"]) or ["?"]
        for b in bugs: per[b][o] += 1
        tot[o] += 1
        if o in ("silent", "repaired_wrong", "double_post", "no-key") and len(ex) < 6:
            c = clean_by_key.get(k, {}); ex.append((bugs, o, [(f, r.get(f), c.get(f)) for f in cols if f in c and r.get(f) != c.get(f)][:3]))
    clean_keys = Counter(key_outcome.values())
    fp = sum(1 for k, o in key_outcome.items() if o == "quarantined" and not ent_dirty[k[0]])
    coll = sum(1 for k, o in key_outcome.items() if o == "quarantined" and ent_dirty[k[0]])
    n = len(raw)
    print(f"GL {d.name}: {n:,} lines -> {len(clean_by_key):,} clean keys, in {secs:.1f}s ({n/secs:,.0f} lines/s)")
    print(f"{'dirty rows by bug type':<26}{'rows':>7}{'quarant.':>9}{'repair ok':>10}{'accepted ok':>12}{'dropped dup':>12}{'survivor ok':>12}{'SILENT':>8}{'BAD':>6}")
    for b, c in sorted(per.items(), key=lambda kv: -sum(kv[1].values())):
        bad = c["silent"] + c["double_post"] + c["no-key"]
        print(f"{b:<26}{sum(c.values()):>7}{c['quarantined']:>9}{c['repaired_ok']:>10}{c['accepted']:>12}{c['dropped']:>12}{c['survivor_ok']:>12}{bad:>8}{c['repaired_wrong']:>6}")
    silent = clean_keys["silent"] + clean_keys["double_post"]
    print(f"\nPOSTED BOOKS, per (journal,line) key of {len(clean_by_key):,}: correct as-is {clean_keys['accepted']:,} | repaired correctly {clean_keys['repaired_ok']:,} | "
          f"quarantined {clean_keys['quarantined']:,} | REPAIRED WRONG {clean_keys['repaired_wrong']:,} | SILENT wrong value {clean_keys['silent']:,} | DOUBLE-POSTED {clean_keys['double_post']:,}")
    print(f"clean-entry FALSE POSITIVE keys: {fp:,} | collateral (clean lines quarantined with a dirty entry, by design): {coll:,}")
    for e in ex: print("   example:", e)
    out = {"lines": n, "seconds": round(secs, 2), "keys": dict(clean_keys), "false_positive_keys": fp, "collateral_keys": coll,
           "by_bug": {k: dict(v) for k, v in per.items()}}
    json.dump(out, open("benchmarks/factory_gl_results.json", "w"), indent=2)
    return out


if __name__ == "__main__":
    main(sys.argv[1])
