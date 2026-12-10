"""GL / journal export reader — layout-tolerant, entry-aware, never crashes on a bad row.

Handles the shapes real accounting systems export:
  * separate Debit / Credit columns         (QuickBooks Journal, Odoo, Zoho, Tally-style)
  * one signed Amount column                (Xero-style)       -> debit-positive by default
  * Amount + Dr/Cr side column
  * blank Date/Entry on continuation lines  (forward-filled, and COUNTED)
  * title rows above the header, 'Total for ...' rows inside the body (skipped, COUNTED)
Every skipped or rejected row is accounted for in ``meta`` / quarantine — nothing vanishes.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from openpyxl import load_workbook

from src.fde.accounting.amounts import parse_amount, parse_minor_cell
from src.fde.core.headers import rank_columns, sniff_delimiter, is_minor_header, norm_header
from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError

ALIASES = {
    # strongest identifiers FIRST: header ranking (not column order) decides, so Xero's blank-prone
    # "Reference" column can never win over its real "Journal ID" column.
    "entry_id": ["journal id", "journal #", "journal number", "journal no", "journal entry id", "journal entry", "entry id",
                 "entry_id", "entry no", "entry number", "je", "je #", "je no", "je number", "voucher", "voucher no",
                 "voucher number", "transaction id", "txn id", "trans #", "transaction #", "num", "reference", "ref", "ref no"],
    "date": ["date", "posting date", "posting_date", "transaction date", "txn date", "entry date",
             "accounting date", "date posted", "trans date"],
    "account": ["account", "account code", "account_code", "account number", "account no", "gl account",
                "account name", "full name", "ledger", "acct", "account id", "ledger account"],
    "debit": ["debit", "debits", "dr", "debit amount", "debit (usd)"],
    "credit": ["credit", "credits", "cr", "credit amount", "credit (usd)"],
    "amount": ["amount", "net amount", "signed amount", "value"],
    "side": ["dr/cr", "d/c", "debit/credit", "side", "dc"],
    "source": ["source", "transaction type"],
    "description": ["description", "memo", "memo/description", "label", "narration", "details", "particulars", "line description"],
}
_TOTAL = re.compile(r"^\s*(grand\s+)?(sub)?total\b|^\s*total for\b|^\s*balance\b|^\s*opening balance|^\s*closing balance|^\s*net movement\b", re.I)


def _norm(h) -> str:
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


@dataclass
class GLReadResult:
    lines: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)      # {source_row, reason, detail, raw}
    meta: dict = field(default_factory=dict)


def _load_rows(path: Path, sheet: Optional[str]) -> tuple[list[list], str]:
    if path.suffix.lower() in (".csv", ".tsv", ".txt"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            text = f.read()
        delim = "\t" if path.suffix.lower() == ".tsv" else sniff_delimiter(text.split("\n", 1)[0])
        return [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)], "csv"
    wb = load_workbook(path, data_only=True)
    names = [sheet] if sheet else wb.sheetnames
    best = None
    for n in names:
        rows = [list(r) for r in wb[n].iter_rows(values_only=True)]
        hdr = _find_header(rows)
        if hdr and (best is None or hdr[2] > best[2][2]):
            best = (n, rows, hdr)
    if best is None:
        raise ValueError(f"No GL/journal header found in {path.name} (need account + debit/credit or amount + date)")
    return best[1], best[0]


def match_columns(row) -> dict:
    """canonical key -> column index (shared ranking: exact header, then unit-suffix stripped)."""
    return rank_columns(row, ALIASES)


def _find_header(rows: list[list]):
    for i, row in enumerate(rows[:40]):
        cols = match_columns(row)
        has_amt = ("debit" in cols and "credit" in cols) or "amount" in cols
        if "account" in cols and has_amt and "date" in cols:
            return i, cols, len(cols)
    return None


def read_gl(path, *, entity: str, currency: str = "USD", unit_scale: int = 1,
            date_order: Optional[str] = None, amount_sign: str = "debit_positive",
            sheet: Optional[str] = None, ffill: bool = True) -> GLReadResult:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(path)
    rows, sheet_name = _load_rows(path, sheet)
    found = _find_header(rows)
    if not found:
        raise ValueError(f"No GL/journal header found in {path.name}")
    hdr_i, cols, _ = found
    res = GLReadResult()
    hdr_row = rows[hdr_i]
    minor_cols = {k: is_minor_header(hdr_row[j]) for k, j in cols.items() if k in ("debit", "credit", "amount")}
    skipped_total = skipped_blank = skipped_zero = ffilled = 0
    last_entry, last_date = None, None

    def cell(row, key):
        j = cols.get(key)
        return row[j] if (j is not None and j < len(row)) else None

    for i, row in enumerate(rows[hdr_i + 1:], start=hdr_i + 2):      # 1-based sheet row
        if all(c is None or str(c).strip() == "" for c in row):
            skipped_blank += 1
            continue
        acct_raw = cell(row, "account")
        first_text = next((str(c).strip() for c in row if isinstance(c, str) and c.strip()), "")
        if _TOTAL.match(first_text) or (acct_raw and _TOTAL.match(str(acct_raw))):
            skipped_total += 1
            continue
        raw = {k: cell(row, k) for k in cols}
        eid = None
        try:
            # entry id / date with controlled forward-fill (QuickBooks continuation lines)
            eid = cell(row, "entry_id")
            eid = str(eid).strip() if eid not in (None, "") else None
            dval = cell(row, "date")
            if eid is None and dval in (None, "") and ffill and last_entry is not None:
                if last_date is None:
                    raise ValueError(f"continuation line of rejected entry {last_entry}")
                eid, dval = last_entry, last_date
                ffilled += 1
            if eid is None:
                # no entry id column at all (e.g. Xero journal): synthesize from date+narration is unsafe
                if "entry_id" in cols:
                    raise ValueError("missing entry id")
                eid = f"ROW{i}"
            posting = parse_period(dval, date_order)
            if acct_raw in (None, "") or not str(acct_raw).strip():
                raise ValueError("missing account")
            account = str(acct_raw).strip()

            if "debit" in cols and "credit" in cols:
                if minor_cols.get("debit") and minor_cols.get("credit"):          # declared minor units: exact ints, no scaling
                    net = Decimal(parse_minor_cell(cell(row, "debit")) - parse_minor_cell(cell(row, "credit"))) / Decimal(100)
                else:
                    d = parse_amount(cell(row, "debit")); c = parse_amount(cell(row, "credit"))
                    net = d - c
            else:
                a = parse_amount(cell(row, "amount"))
                side = _norm(cell(row, "side"))
                if side in ("dr", "debit", "d"):
                    net = abs(a)
                elif side in ("cr", "credit", "c"):
                    net = -abs(a)
                elif amount_sign == "credit_positive":
                    net = -a
                else:
                    net = a
            minor = to_minor(net, unit_scale, currency)
        except (PeriodError, MoneyError, ValueError) as e:
            reason = "bad_date" if isinstance(e, PeriodError) else "data_error"
            rej_eid = str(eid or raw.get("entry_id") or last_entry or "")
            if eid is not None:
                last_entry, last_date = eid, None        # later continuation lines must NOT attach to a stale entry
            res.rejected.append({"source_row": i, "reason": reason, "detail": str(e),
                                 "entry_id": rej_eid,
                                 "account": str(raw.get("account") or "")})
            continue
        last_entry, last_date = eid, posting
        if minor == 0:
            skipped_zero += 1
            continue
        res.lines.append({
            "entity": entity, "entry_id": eid, "posting_date": posting, "account_label": account,
            "debit_minor": minor if minor > 0 else 0, "credit_minor": -minor if minor < 0 else 0,
            "source_row": i, "description": str(cell(row, "description") or "")[:200],
            "source": str(cell(row, "source") or "").strip(),
        })
    res.meta = {
        "sheet": sheet_name, "header_row": hdr_i + 1, "columns": {k: v for k, v in cols.items()},
        "layout": "debit_credit" if ("debit" in cols and "credit" in cols) else ("amount_side" if "side" in cols else "signed_amount"),
        "raw_rows": len(rows), "skipped_total_rows": skipped_total, "skipped_blank_rows": skipped_blank,
        "skipped_zero_lines": skipped_zero, "forward_filled_lines": ffilled,
        "rejected_rows": len(res.rejected), "lines": len(res.lines),
        "body_rows": len(rows) - hdr_i - 1,
    }
    m = res.meta
    m["rows_accounted"] = (m["skipped_total_rows"] + m["skipped_blank_rows"] + m["skipped_zero_lines"]
                           + m["rejected_rows"] + m["lines"]) == m["body_rows"]
    return res
