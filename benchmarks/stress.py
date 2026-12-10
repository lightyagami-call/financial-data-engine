"""Industrial stress + chaos benchmark for the GL pipeline.

CHAOS  takes the REAL Xero export, injects seeded defects with known truth, and measures
         * detection rate        (injected corruption is quarantined / flagged)
         * SILENT CORRUPTION     (posted books differ from the truth of the untouched entries)  -> must be 0
         * cosmetic invariance   (shuffled rows, text money, blank rows, shifted header => identical books)
SCALE  generates N-line ledgers, runs each in its own process, and reports time, lines/s, peak RSS and exactness
       against an independent aggregation.  Scaling is judged by the exponent between sizes (1.0 = linear).

    python -m benchmarks.stress --chaos --trials 20
    python -m benchmarks.stress --scale 10000 50000 200000
"""
from __future__ import annotations

import argparse, copy, csv, json, os, random, resource, subprocess, sys, tempfile, time
from collections import defaultdict
from pathlib import Path

REAL = Path("corpus/real_system_demo/xero_demo_global_gl_2026.xlsx")
COA = "config/coa/xero_demo_global_v1.json"


def _coa():
    from src.fde.config.coa import load_coa
    c = load_coa(COA)
    return c, c.to_entries()


# ------------------------------------------------------------------ real entries (independent of engine code)
def real_entries() -> list[dict]:
    from openpyxl import load_workbook
    ws = load_workbook(REAL, data_only=True).active
    ents: dict = {}
    for r in ws.iter_rows(min_row=6, values_only=True):
        if hasattr(r[0], "year"):
            e = ents.setdefault(str(r[5]), {"id": str(r[5]), "lines": []})
            e["lines"].append({"date": r[0], "account": r[1], "source": r[2], "desc": r[3], "ref": r[4],
                               "dr": round((r[6] or 0) * 100), "cr": round((r[7] or 0) * 100)})
    return list(ents.values())


def truth_net(entries, skip=()) -> dict:
    t = defaultdict(int)
    for e in entries:
        if e["id"] in skip:
            continue
        for l in e["lines"]:
            t[l["account"]] += l["dr"] - l["cr"]
    return {k: v for k, v in t.items() if v}


def write_xlsx(entries, path, *, text_amounts=False, shuffle=0, blank_every=0, title_rows=2, bad_date=None, drop_tail=0):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    for i in range(title_rows):
        ws.append([f"Demo Company - General Ledger Detail {i}"])
    ws.append(["Date", "Account", "Source", "Description", "Reference", "Journal ID", "Debit", "Credit"])
    rows = [(e["id"], l) for e in entries for l in e["lines"]]
    if shuffle:
        random.Random(shuffle).shuffle(rows)
    if drop_tail:
        rows = rows[: len(rows) - drop_tail]
    for k, (eid, l) in enumerate(rows):
        money = lambda v: None if v == 0 else (f"{v/100:,.2f}" if text_amounts else v / 100)
        d = "31/13/2026" if (bad_date and (eid, l["account"]) == bad_date and l["dr"] + l["cr"] > 0) else l["date"]
        ws.append([d, l["account"], l["source"], l["desc"], l["ref"], int(eid), money(l["dr"]), money(l["cr"])])
        if blank_every and k % blank_every == blank_every - 1:
            ws.append([])
    ws.append(["Total", None, None, None, None, None, None, None])
    wb.save(path)
    return [e for _, e in [(0, e) for e in entries]]


# ------------------------------------------------------------------ chaos
def run_engine(path, tag, tmp):
    from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
    c, coa = _coa()
    r = run_gl_pipeline(path, tag, GLConfig(entity="X", data_provenance="real_system_demo", coa_version=c.version), coa,
                        out_dir=Path(tmp) / tag)
    code = {e.account_code: e.account_name for e in coa}
    net = defaultdict(int)
    for row in r.tb_df.iter_rows(named=True):
        net[code[row["account_code"]]] += row["net_minor"]
    return r, {k: v for k, v in net.items() if v}


def chaos(trials: int, seed: int = 1) -> list[dict]:
    base = real_entries()
    out = []
    kinds = ["unbalanced", "unknown_account", "bad_date", "sign_flip", "duplicate_entry", "truncated",
             "text_money", "shuffled", "blank_rows", "shifted_header"]
    with tempfile.TemporaryDirectory() as tmp:
        for kind in kinds:
            det = silent = ok = 0
            for t in range(trials):
                rng = random.Random(seed * 100003 + hash(kind) % 9973 + t)
                ents = copy.deepcopy(base)
                pick = rng.sample(range(len(ents)), 3)
                corrupted: set = set(); kw = {}
                if kind == "unbalanced":
                    for i in pick:
                        ents[i]["lines"][0]["dr" if ents[i]["lines"][0]["dr"] else "cr"] += rng.randint(1, 500); corrupted.add(ents[i]["id"])
                elif kind == "unknown_account":
                    for i in pick:
                        ents[i]["lines"][0]["account"] = "Mystery Account " + str(rng.randint(1, 99)); corrupted.add(ents[i]["id"])
                elif kind == "sign_flip":
                    for i in pick:
                        l = ents[i]["lines"][0]; l["dr"], l["cr"] = l["cr"], l["dr"]
                        if l["dr"] != l["cr"]: corrupted.add(ents[i]["id"])
                elif kind == "bad_date":
                    e = ents[pick[0]]; kw["bad_date"] = (e["id"], e["lines"][0]["account"]); corrupted.add(e["id"])
                elif kind == "duplicate_entry":
                    d = copy.deepcopy(ents[pick[0]]); d["id"] = str(9000 + t); ents.append(d)       # a double import under a new id
                elif kind == "truncated":
                    n = sum(len(e["lines"]) for e in ents); k = rng.randint(1, 12); kw["drop_tail"] = k
                    flat = [(e["id"], j) for e in ents for j in range(len(e["lines"]))]
                    cut = flat[len(flat) - k:]
                    touched = defaultdict(int)
                    for eid, _ in cut: touched[eid] += 1
                    for e in ents:
                        if e["id"] in touched:
                            (corrupted.add(e["id"]) if touched[e["id"]] < len(e["lines"]) else corrupted.add(e["id"]))  # partial OR wholly lost -> not in books
                elif kind == "text_money": kw["text_amounts"] = True
                elif kind == "shuffled": kw["shuffle"] = rng.randint(1, 10**6)
                elif kind == "blank_rows": kw["blank_every"] = rng.randint(2, 9)
                elif kind == "shifted_header": kw["title_rows"] = rng.randint(0, 12)
                p = Path(tmp) / f"{kind}_{t}.xlsx"
                write_xlsx(ents, p, **kw)
                r, net = run_engine(p, f"{kind}_{t}", tmp)
                expected = truth_net(ents, skip=corrupted if kind != "duplicate_entry" else ())
                if kind == "duplicate_entry":
                    expected = truth_net(ents)                                      # a duplicate IS posted, but must be FLAGGED
                if kind == "truncated":
                    expected = truth_net(ents, skip=corrupted)
                books_ok = (net == expected)
                if corrupted:
                    flagged = (r.quarantined_entries >= 1) or r.gate.value != "PASS"
                    det += int(flagged)
                elif kind == "duplicate_entry":
                    flagged = r.checks["no_duplicate_entries"] is False
                    det += int(flagged)
                else:
                    ok += int(books_ok)
                silent += int(not books_ok)
            out.append({"defect": kind, "trials": trials, "flagged": det if (kind in ("unbalanced", "unknown_account", "sign_flip", "bad_date", "truncated", "duplicate_entry")) else None,
                        "cosmetic_identical_books": ok if kind in ("text_money", "shuffled", "blank_rows", "shifted_header") else None,
                        "silent_corruption": silent})
    return out


# ------------------------------------------------------------------ scale
def make_csv(path, n_lines, seed=5):
    _, coa = _coa()
    names = [e.account_name for e in coa]
    rng = random.Random(seed); net = defaultdict(int); lines = 0; eid = 0
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["Date", "Account", "Source", "Description", "Reference", "Journal ID", "Debit", "Credit"])
        while lines < n_lines:
            eid += 1; k = rng.choice([2, 2, 3, 4])
            accts = rng.sample(names, k); amts = [rng.randint(100, 500000) for _ in range(k - 1)]
            amts.append(sum(amts)); sides = ([1] * (k - 1)) + [-1]
            if rng.random() < .5: sides = [-s for s in sides]
            y = 2021 + rng.randint(0, 4); d = f"{y}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"
            for a, v, s in zip(accts, amts, sides):
                w.writerow([d, a, "Journal", f"line {eid}", "", eid, f"{v/100:.2f}" if s > 0 else "", f"{v/100:.2f}" if s < 0 else ""])
                net[a] += s * v; lines += 1
    return {k: v for k, v in net.items() if v}, eid, lines


def scale_one(n_lines: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "big.csv"
        truth, entries, lines = make_csv(p, n_lines)
        t0 = time.perf_counter()
        r, net = run_engine(p, "scale", tmp)
        dt = time.perf_counter() - t0
        return {"lines": lines, "entries": entries, "seconds": round(dt, 2), "lines_per_s": round(lines / dt),
                "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
                "gate": r.gate.value, "books_exact": net == truth, "journal_rows": r.journal_df.height,
                "identity_ok": r.checks["assets_eq_liabilities_plus_equity"]}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--chaos", action="store_true"); ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--scale", nargs="*", type=int); ap.add_argument("--scale-one", type=int); ap.add_argument("--out", default="benchmarks/stress_results.json")
    a = ap.parse_args()
    res = {}
    if a.scale_one:
        print(json.dumps(scale_one(a.scale_one))); return
    if a.chaos:
        res["chaos"] = chaos(a.trials)
        print(f"{'defect':<18}{'trials':>7}{'flagged':>9}{'cosmetic-same':>15}{'SILENT':>8}")
        for r in res["chaos"]:
            print(f"{r['defect']:<18}{r['trials']:>7}{str(r['flagged']):>9}{str(r['cosmetic_identical_books']):>15}{r['silent_corruption']:>8}")
    if a.scale:
        res["scale"] = []
        for n in a.scale:
            o = subprocess.run([sys.executable, "-m", "benchmarks.stress", "--scale-one", str(n)], capture_output=True, text=True, timeout=900)
            row = json.loads(o.stdout.strip().splitlines()[-1]); res["scale"].append(row); print(row)
    if res:
        Path(a.out).write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
