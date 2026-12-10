"""Layout-tolerant table loader shared by Phases 4-6 (MRR, budget, invoices).

* finds the header row by canonical-alias scoring (title rows above are fine)
* long layout  -> one dict per row with canonical keys
* wide layout  -> every header that PARSES AS A PERIOD becomes a period column (unpivot helper)
* 'Total'/'Subtotal' rows are separated out and RETURNED (used as control totals), never dropped silently
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from openpyxl import load_workbook

from src.fde.core.periods import parse_period, PeriodError
from src.fde.core.headers import norm_header, rank_columns, sniff_delimiter

_TOTAL = re.compile(r"^\s*(grand\s+)?(sub)?total\b|^\s*total for\b|^\s*net movement\b", re.I)


def norm(h) -> str:
    return norm_header(h)


@dataclass
class Table:
    rows: list[dict] = field(default_factory=list)        # canonical keys + "_row"
    totals: list[dict] = field(default_factory=list)      # rows that looked like Total/Subtotal
    period_cols: dict = field(default_factory=dict)       # header -> date (wide layout)
    meta: dict = field(default_factory=dict)


def _raw_rows(path: Path, sheet: Optional[str]) -> list[list]:
    if path.suffix.lower() in (".csv", ".tsv", ".txt"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            text = f.read()
        delim = "\t" if path.suffix.lower() == ".tsv" else sniff_delimiter(text.split("\n", 1)[0])
        return [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)]
    wb = load_workbook(path, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _as_period(h, date_order=None) -> Optional[date]:
    if h is None or (isinstance(h, str) and not h.strip()):
        return None
    try:
        return parse_period(h, date_order)
    except PeriodError:
        return None


def load_table(path, aliases: dict[str, list[str]], required: list[str], *, wide_ok: bool = False,
               sheet: Optional[str] = None, date_order: Optional[str] = None) -> Table:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    raw = _raw_rows(path, sheet)
    best = None                                   # (score, header_row, cols, period_cols)
    for i, row in enumerate(raw[:40]):
        cols = rank_columns(row, aliases)
        used = set(cols.values())
        if all(k in cols for k in required):
            period_cols = {}
            if wide_ok:
                for j, h in enumerate(row):
                    if j in used:
                        continue
                    pd_ = _as_period(h, date_order)
                    if pd_ is not None:
                        period_cols[j] = pd_
            score = len(cols) + len(period_cols)
            if best is None or score > best[0]:
                best = (score, i, cols, period_cols)
    if best is None:
        raise ValueError(f"{path.name}: no header with required columns {required}")
    _, hi, cols, pcols = best
    t = Table(period_cols={str(raw[hi][j]): p for j, p in pcols.items()})
    skipped_blank = 0
    for i, row in enumerate(raw[hi + 1:], start=hi + 2):
        if all(c is None or str(c).strip() == "" for c in row):
            skipped_blank += 1
            continue
        rec = {k: (row[j] if j < len(row) else None) for k, j in cols.items()}
        rec["_row"] = i
        if pcols:
            rec["_periods"] = {p: (row[j] if j < len(row) else None) for j, p in pcols.items()}
        first_text = next((str(c).strip() for c in row if isinstance(c, str) and c.strip()), "")
        if _TOTAL.match(first_text):
            t.totals.append(rec)
        else:
            t.rows.append(rec)
    t.meta = {"header_row": hi + 1, "columns": cols, "layout": "wide" if pcols else "long",
              "body_rows": len(raw) - hi - 1, "blank_rows": skipped_blank, "total_rows": len(t.totals),
              "data_rows": len(t.rows)}
    return t
