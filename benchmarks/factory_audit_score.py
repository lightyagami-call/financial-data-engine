"""Score an export directory against the answer keys (benchmark only; the engine never reads them).

Usage: python -m benchmarks.factory_audit_score <export_dir> <data_dir_with_clean_files>

For every table: how many POSTED rows differ from the clean row (WRONG) or are not in the clean file (extra = double post),
and how many rows were held in review/ (split into truly dirty vs clean = false holds).
"""
from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

from src.fde.tables.core import read_text_robust

TABLES = "gl_journals invoices payments credit_notes mrr_panel budget_plan pnl_statement balance_sheet cash_flow trial_balance".split()


def _rd(p):
    t = read_text_robust(p)
    first = t.split("\n", 1)[0]
    d = ";" if first.count(";") > first.count(",") else ","
    return list(csv.DictReader(io.StringIO(t, newline=""), delimiter=d))


def score(exp: Path, data: Path) -> dict:
    out = {}
    for t in TABLES:
        if not (exp / "posted" / f"{t}.csv").exists():
            continue
        cl = {r["row_uid"]: r for r in _rd(data / f"clean_{t}.csv")}

        def cmp(rows):
            wrong = extra = 0
            for r in rows:
                c = cl.get(r["row_uid"])
                if c is None:
                    extra += 1
                elif any(r.get(k) != v for k, v in c.items() if k in r):
                    wrong += 1
            return wrong, extra

        P, R = _rd(exp / "posted" / f"{t}.csv"), _rd(exp / "review" / f"{t}.csv")
        pw, pe = cmp(P)
        rw, re_ = cmp(R)
        out[t] = dict(posted=len(P), posted_wrong=pw, posted_extra=pe, review=len(R), review_dirty=rw + re_,
                      review_clean_false_hold=len(R) - rw - re_, wrong_if_no_auditor=pw + pe + rw + re_)
    return out


def main():
    res = score(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"{'table':<16}{'posted':>7}{'WRONG':>7}{'extra':>6} | {'review':>6}{'dirty':>7}{'false-hold':>11} | wrong without auditor")
    for t, s in res.items():
        print(f"{t:<16}{s['posted']:>7}{s['posted_wrong']:>7}{s['posted_extra']:>6} | {s['review']:>6}{s['review_dirty']:>7}"
              f"{s['review_clean_false_hold']:>11} | {s['wrong_if_no_auditor']}")
    tot = lambda k: sum(s[k] for s in res.values())
    print(f"{'TOTAL':<16}{tot('posted'):>7}{tot('posted_wrong'):>7}{tot('posted_extra'):>6} | {tot('review'):>6}{tot('review_dirty'):>7}"
          f"{tot('review_clean_false_hold'):>11} | {tot('wrong_if_no_auditor')}")


if __name__ == "__main__":
    main()
