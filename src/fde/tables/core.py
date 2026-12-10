"""Flat-table validation primitives (CSV exports with per-row dirt): parse, normalise, repair-by-evidence or quarantine.

Principles (each learned from the sandbox traps):
  * A value is REPAIRED only when independent evidence in the same data fixes it uniquely (an identity, a customer's other
    rows, a month-grain constraint). Otherwise the row is QUARANTINED. A guess is never applied.
  * Derived fields (variance, ARR, LTV, closing MRR) are recomputed from base fields; a mismatch is recorded as a flag.
  * Every row ends in exactly one decision: accepted | repaired | quarantined.   Nothing is dropped silently.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from src.fde.accounting.amounts import parse_amount
from src.fde.core.money import MoneyError
from src.fde.core.periods import parse_period, PeriodError

MISSING = {"", "n/a", "na", "null", "none", "tbd", "nan"}
_DEC_COMMA = re.compile(r"^\d+,\d{1,2}$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass
class RowResult:
    idx: int
    raw: dict
    out: dict = field(default_factory=dict)          # normalised / repaired values
    flags: list = field(default_factory=list)        # every anomaly seen, even if repaired
    repairs: dict = field(default_factory=dict)      # field -> (old, new, method)
    quarantine: Optional[str] = None                 # reason, or None
    decision: str = "accepted"

    def q(self, reason: str):
        if self.quarantine is None:
            self.quarantine = reason
        self.flags.append(reason)

    def repair(self, f: str, old, new, how: str, flag: str):
        self.repairs[f] = (old, new, how); self.out[f] = new; self.flags.append(flag)

    def finish(self):
        self.decision = "quarantined" if self.quarantine else ("repaired" if self.repairs else "accepted")
        return self


ENCODING_FALLBACKS: set[str] = set()   # files that were not valid UTF-8 and were read as cp1252 (reported in manifest)


def read_text_robust(path) -> str:
    """UTF-8 (with or without BOM) first; if the bytes are not valid UTF-8, fall back to cp1252 and record the file.
    cp1252 is the usual encoding of Excel-on-Windows CSV exports. A file that is neither raises (never guessed further)."""
    from pathlib import Path as _P
    b = _P(path).read_bytes()
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        ENCODING_FALLBACKS.add(str(path))
        return b.decode("cp1252")


def read_csv(path) -> list[dict]:
    import io
    return list(csv.DictReader(io.StringIO(read_text_robust(path), newline="")))


def has_ctrl(s) -> bool:
    return bool(_CTRL.search(str(s or "")))


def money(raw) -> Optional[Decimal]:
    """Dirty money -> Decimal; None if the cell is an explicit missing token; MoneyError if unparseable."""
    s = str(raw if raw is not None else "").strip()
    if s.lower() in MISSING:
        return None
    if s.lower().lstrip("+-") in ("inf", "infinity"):
        raise MoneyError("non-finite")
    if _DEC_COMMA.match(s):                      # '1234,56' (decimal comma, no thousands separator)
        s = s.replace(",", ".")
    return parse_amount(s)


def number(raw) -> Optional[Decimal]:
    return money(raw)


def month_grain(raw):
    """A month-grain field MUST land on day 1. Try DMY and MDY; accept only if exactly one interpretation does.
    (Sandbox trap: '01/05/2023' is DD/MM but '12-01-2023' is MM-DD in the same column.)"""
    s = str(raw or "").strip()
    cands = set()
    for order in ("DMY", "MDY"):
        try:
            cands.add(parse_period(s, order))
        except PeriodError:
            pass
    ok = {d for d in cands if d.day == 1}
    if len(ok) == 1:
        return ok.pop()
    raise PeriodError(f"no unique day-1 interpretation of {s!r} (candidates {sorted(map(str, cands))})")


def close(a, b, tol="0.01") -> bool:
    return abs(Decimal(a) - Decimal(b)) <= Decimal(tol)


def modal(values, min_share=0.9):
    from collections import Counter
    if not values:
        return None
    v, n = Counter(values).most_common(1)[0]
    return v if n / len(values) >= min_share else None


_DATE3 = re.compile(r"^\s*(\d{1,2})([-/.])(\d{1,2})\2(\d{4})\s*$")


def learn_conventions(values, min_purity: float = 0.97) -> dict:
    """Per separator, learn DMY vs MDY from the UNAMBIGUOUS values in the same column (first part > 12 => DMY,
    second part > 12 => MDY). Sandbox trap: '22/01/2025' (DMY) and '12-11-2023' (MDY) coexist in one column, so a single
    declared order silently mis-dates half of them. A separator with no clear majority gets no convention (=> quarantine)."""
    from collections import Counter, defaultdict
    votes = defaultdict(Counter)
    for v in values:
        m = _DATE3.match(str(v or ""))
        if not m:
            continue
        a, sep, b = int(m[1]), m[2], int(m[3])
        if a > 12 and b <= 12:
            votes[sep]["DMY"] += 1
        elif b > 12 and a <= 12:
            votes[sep]["MDY"] += 1
    conv = {}
    for sep, c in votes.items():
        order, n = c.most_common(1)[0]
        if n / sum(c.values()) >= min_purity and sum(c.values()) >= 20:
            conv[sep] = order
    return conv


def parse_with_conventions(raw, conv: dict):
    s = str(raw or "").strip()
    m = _DATE3.match(s)
    if m and m[2] in conv:
        return parse_period(s, conv[m[2]])
    return parse_period(s)                      # unambiguous or ISO/month-name; ambiguous => PeriodError


def keeper_index(ids: list[str], canon) -> dict:
    """group key -> index of the row to KEEP. The row whose raw id is already canonical wins; otherwise the first.
    Makes duplicate handling independent of row order (shuffle-invariant)."""
    keep: dict = {}
    for i, raw in enumerate(ids):
        k = canon(raw)
        if k not in keep or (raw == k and ids[keep[k]] != k):
            keep[k] = i
    return keep
