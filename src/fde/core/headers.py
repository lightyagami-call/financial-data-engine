"""Header + delimiter normalisation shared by every reader.

Real exports differ in ways that have nothing to do with meaning: 'customer_id' vs 'Customer ID', ';' vs ',' separators,
unit suffixes ('debit_usd_minor'). These are normalised here, once, instead of per-alias.
"""
from __future__ import annotations

import re

_SUFFIX = re.compile(r"(\s+(usd|eur|gbp|inr|minor|major|local))+$")
CANDIDATES = [",", ";", "\t", "|"]


def norm_header(h) -> str:
    return re.sub(r"\s+", " ", str(h if h is not None else "").strip().lower().replace("_", " "))


def strip_unit(n: str) -> str:
    """'debit usd minor' -> 'debit';  'amount minor' -> 'amount'."""
    return _SUFFIX.sub("", n)


def is_minor_header(h) -> bool:
    return "minor" in norm_header(h).split()


def sniff_delimiter(first_line: str) -> str:
    """Pick the candidate that appears most in the header line (quotes ignored: header lines are rarely quoted)."""
    best = max(CANDIDATES, key=lambda d: first_line.count(d))
    return best if first_line.count(best) > 0 else ","


def rank_columns(row, aliases: dict) -> dict:
    """canonical key -> column index. Header is matched exactly, then with unit suffix stripped. Best alias rank wins,
    one column serves one key."""
    al_n = {k: [norm_header(a) for a in v] for k, v in aliases.items()}
    cand = []
    for j, h in enumerate(row):
        n = norm_header(h)
        if not n:
            continue
        for stage, name in enumerate((n, strip_unit(n))):
            hit = False
            for key, al in al_n.items():
                if name in al:
                    cand.append((stage, al.index(name), j, key)); hit = True
            if hit:
                break
    cols, used = {}, set()
    for stage, rank, j, key in sorted(cand):
        if key not in cols and j not in used:
            cols[key] = j; used.add(j)
    return cols
