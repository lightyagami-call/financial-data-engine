"""TB reader — hardened for real data.

- Quarantines bad rows (never crashes on single row)
- Handles 3 date formats (ISO, DD/MM/YYYY, DD-MM-YYYY)
- Preserves all extra columns in metadata
- Returns balance detail on failure
"""
from datetime import date, datetime
from pathlib import Path
from typing import Optional
from openpyxl import load_workbook

from src.fde.grains.journal import JournalLine


REQUIRED_COLS = {"Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit"}
DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"]


def _parse_date(v) -> date:
    """Try multiple formats. Raises ValueError if none match."""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unparseable date: {v!r} (tried {DATE_FORMATS})")


def _parse_amount(v) -> int:
    """Parse debit/credit to minor units (paise). Handles str, float, int."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return 0
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        # Half-up rounding (accounting standard), not Python's banker's rounding
        # 1000.5 -> 1001 (not 1000)
        return int(v + 0.5) if v >= 0 else int(v - 0.5)
    s = str(v).strip().replace(",", "").replace(" ", "")
    try:
        return int(float(s))
    except ValueError:
        raise ValueError(f"Unparseable amount: {v!r}")


def read_tb_xlsx(path: Path) -> tuple[list[JournalLine], list[dict], dict]:
    """
    Returns: (valid_lines, quarantined_rows, metadata).
    NEVER raises on bad row — quarantines it with reason.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"TB not found: {path}")

    wb = load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("Empty TB file")

    header = [str(c).strip() if c else "" for c in rows[0]]
    header_map = {name: idx for idx, name in enumerate(header)}
    missing = REQUIRED_COLS - set(header_map.keys())
    if missing:
        raise ValueError(f"Missing required columns: {missing}")

    extra_columns = [h for h in header if h and h not in REQUIRED_COLS]

    valid: list[JournalLine] = []
    quarantined: list[dict] = []

    for row_idx, row in enumerate(rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue  # blank row, skipped (not quarantined)

        try:
            raw_id = row[header_map["Entry_ID"]]
            if raw_id is None:
                raise ValueError("Empty Entry_ID (None)")
            entry_id = str(raw_id).strip()
            if not entry_id:
                raise ValueError("Empty Entry_ID")
            posting_date = _parse_date(row[header_map["Posting_Date"]])
            account_code = str(row[header_map["Account_Code"]]).strip()
            if not account_code:
                raise ValueError("Empty Account_Code")
            debit = _parse_amount(row[header_map["Debit"]])
            credit = _parse_amount(row[header_map["Credit"]])

            line = JournalLine(
                entity="ENTITY_A", entry_id=entry_id,
                posting_date=posting_date, account_code=account_code,
                debit_minor=debit, credit_minor=credit,
                source_row=row_idx,
            )
            valid.append(line)
        except Exception as e:
            quarantined.append({
                "source_row": row_idx,
                "reason": type(e).__name__,
                "detail": str(e)[:200],
                "raw_row": [str(c)[:50] if c is not None else "" for c in row],
            })

    meta = {
        "raw_rows": len(rows) - 1,
        "valid_lines": len(valid),
        "quarantined": len(quarantined),
        "header": header,
        "extra_columns": extra_columns,
    }
    return valid, quarantined, meta


def verify_balance(lines: list[JournalLine]) -> dict:
    """Detailed balance report — includes imbalance amounts on failure."""
    total_debit = sum(l.debit_minor for l in lines)
    total_credit = sum(l.credit_minor for l in lines)
    imbalance = total_debit - total_credit

    # Per-period
    by_period: dict[str, dict[str, int]] = {}
    for l in lines:
        key = l.posting_date.isoformat()
        by_period.setdefault(key, {"debit": 0, "credit": 0})
        by_period[key]["debit"] += l.debit_minor
        by_period[key]["credit"] += l.credit_minor

    period_balance = {
        p: {
            "debit": v["debit"], "credit": v["credit"],
            "imbalance": v["debit"] - v["credit"],
            "balanced": v["debit"] == v["credit"],
        }
        for p, v in by_period.items()
    }

    return {
        "total_debits": total_debit,
        "total_credits": total_credit,
        "imbalance": imbalance,
        "globally_balanced": imbalance == 0,
        "period_balance": period_balance,
        "all_periods_balanced": all(p["balanced"] for p in period_balance.values()),
        "period_count": len(period_balance),
    }
