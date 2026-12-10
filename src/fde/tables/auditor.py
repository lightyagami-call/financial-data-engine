"""Independent output auditor: the last gate before anything is written to posted/.

Position: AFTER the engine decided, BEFORE export. It never changes engine logic and never
reuses engine rules or any dataset-specific bug list. It only looks at the engine's final
output and asks: "is there positive evidence this row is clean?"  Rows the engine accepted
but the auditor cannot stand behind are moved from posted/ to review/ (never silently posted).

Generic, schema-free checks (everything is mined from the data itself):
  C1 conservation      every raw row ends in exactly one lane; no row vanishes
  C2 unlogged change   a value that differs from raw must have a repair-log entry
  C3 double post       identical rows posted twice
  C4 mined invariants  a+b=c / a-b=c / a*b=c holding for >=97% of rows -> violators held
  C5 sign consistency  a numeric column keeps one sign within a category (>=90%) -> minority held
  C6 mined dependency  low-cardinality X almost always determines Y (>=95%) -> violators held
  C7 rare vocabulary   a value seen once in a column that has a real vocabulary -> held
"""
from __future__ import annotations

import itertools
import re
from collections import Counter, defaultdict

_INT = re.compile(r"^-?\d+$")
MIN_ROWS = 30
INV_THRESH = 0.97
SIGN_THRESH = 0.90
FD_THRESH = 0.95


def _is_int(v) -> bool:
    return isinstance(v, str) and bool(_INT.match(v.strip()))


def _numeric_cols(rows: list[dict], cols: list[str]) -> list[str]:
    out = []
    for c in cols:
        vals = [r[c] for r in rows if r.get(c, "") not in ("", None)]
        if len(vals) >= MIN_ROWS and sum(_is_int(v) for v in vals) / len(vals) >= 0.9:
            out.append(c)
    return out


def _cat_cols(rows: list[dict], cols: list[str], num: set, max_card: int) -> list[str]:
    out = []
    for c in cols:
        if c in num:
            continue
        cnt = Counter(r.get(c, "") for r in rows)
        # a real category repeats: id-like columns (values seen once or twice) are not categories
        if 2 <= len(cnt) <= max_card and all(n >= 3 for v, n in cnt.items() if v != ""):
            out.append(c)
    return out


def audit_table(raw: list[dict], results: list, final: dict[int, dict]) -> tuple[dict[int, list[str]], dict]:
    """final: {row position -> final posted row dict} for every non-quarantined row.
    Returns ({row position -> [audit reasons]} for rows that must NOT be posted, report)."""
    held: dict[int, list[str]] = defaultdict(list)
    report = {"conservation_ok": True, "conservation_errors": [], "checks": Counter()}

    # C1 conservation: one result per raw row, valid lane, quarantine always has a reason
    if len(raw) != len(results):
        report["conservation_ok"] = False
        report["conservation_errors"].append(f"raw rows {len(raw)} != engine results {len(results)}")
    for i, x in enumerate(results[: len(raw)]):
        if x.decision not in ("accepted", "repaired", "quarantined"):
            report["conservation_ok"] = False
            report["conservation_errors"].append(f"row {i}: unknown decision {x.decision!r}")
        if x.decision == "quarantined" and not x.quarantine:
            report["conservation_ok"] = False
            report["conservation_errors"].append(f"row {i}: quarantined without reason")

    if not final:
        return held, _fin(report, held)
    cols = [c for c in next(iter(final.values())).keys() if not c.endswith("_uid")]

    # C2 unlogged change: final value differs from raw but no repair-log entry
    for i, row in final.items():
        x = results[i]
        for c in cols:
            if row.get(c, "") != raw[i].get(c, "") and c not in x.repairs:
                held[i].append(f"audit_unlogged_change:{c}")
                report["checks"]["unlogged_change"] += 1

    # C3 double post (identical content, ignoring *_uid columns)
    seen: dict[tuple, int] = {}
    for i in sorted(final):
        k = tuple(final[i].get(c, "") for c in cols)
        if k in seen:
            held[i].append("audit_double_post")
            report["checks"]["double_post"] += 1
        else:
            seen[k] = i

    rows = [final[i] for i in sorted(final)]
    idxs = sorted(final)
    if len(rows) < MIN_ROWS:
        return held, _fin(report, held)
    num = _numeric_cols(rows, cols)
    numset = set(num)

    def iv(r, c):
        v = r.get(c, "")
        return int(v) if _is_int(v) else None

    # C4 mined arithmetic invariants
    for a, b, c in itertools.permutations(num, 3):
        for op, fn in (("+", lambda x, y: x + y), ("-", lambda x, y: x - y), ("*", lambda x, y: x * y)):
            if op in "+*" and a > b:
                continue
            ok, bad, tot = 0, [], 0
            for i in idxs:
                x_, y_, z_ = iv(final[i], a), iv(final[i], b), iv(final[i], c)
                if None in (x_, y_, z_):
                    continue
                tot += 1
                if abs(fn(x_, y_) - z_) <= 1:
                    ok += 1
                else:
                    bad.append(i)
            if tot >= MIN_ROWS and ok / tot >= INV_THRESH and bad and ok / tot < 1.0:
                # skip trivial relations where one operand is (almost) always zero
                nz = sum(1 for i in idxs if iv(final[i], a) not in (0, None) and iv(final[i], b) not in (0, None))
                if nz < MIN_ROWS * 0.5:
                    continue
                for i in bad:
                    held[i].append(f"audit_invariant:{a}{op}{b}={c}")
                report["checks"]["invariant"] += len(bad)

    # C5 sign consistency within category
    for g in _cat_cols(rows, cols, numset, 60):
        for v in num:
            grp = defaultdict(list)
            for i in idxs:
                n = iv(final[i], v)
                if n:
                    grp[final[i].get(g, "")].append((i, n))
            for gv, items in grp.items():
                if len(items) < 5:
                    continue
                pos = [i for i, n in items if n > 0]
                neg = [i for i, n in items if n < 0]
                major, minor = (pos, neg) if len(pos) >= len(neg) else (neg, pos)
                if minor and len(major) / len(items) >= SIGN_THRESH:
                    for i in minor:
                        held[i].append(f"audit_sign_outlier:{v}|{g}={gv}")
                    report["checks"]["sign_outlier"] += len(minor)

    # C6 mined dependencies between low-cardinality columns
    cats = _cat_cols(rows, cols, numset, 12)
    for x_c, y_c in itertools.permutations(cats, 2):
        by_x = defaultdict(list)
        for i in idxs:
            by_x[final[i].get(x_c, "")].append(i)
        covered, agree, bad = 0, 0, []
        for xv, members in by_x.items():
            if len(members) < 8:
                continue
            cnt = Counter(final[i].get(y_c, "") for i in members)
            mode, m = cnt.most_common(1)[0]
            covered += len(members)
            agree += m
            if m / len(members) >= FD_THRESH and m < len(members):
                bad += [i for i in members if final[i].get(y_c, "") != mode]
        if covered >= MIN_ROWS and agree / covered >= FD_THRESH and bad:
            for i in bad:
                held[i].append(f"audit_dependency:{x_c}->{y_c}")
            report["checks"]["dependency"] += len(bad)

    # C7 rare vocabulary: column with >=2 genuine categories (each seen >=3x); singletons are suspect
    for c in cols:
        if c in numset:
            continue
        cnt = Counter(final[i].get(c, "") for i in idxs)
        if len(cnt) > 15 or sum(1 for v, n in cnt.items() if v != "" and n >= 3) < 2:
            continue
        for i in idxs:
            v = final[i].get(c, "")
            if v != "" and cnt[v] == 1 and len(idxs) >= 50:
                held[i].append(f"audit_rare_value:{c}={v}")
                report["checks"]["rare_value"] += 1

    return held, _fin(report, held)


def _fin(report: dict, held: dict) -> dict:
    report["checks"] = dict(report["checks"])
    report["rows_held"] = len(held)
    return report
