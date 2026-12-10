"""Human-format amount parsing for exports (QuickBooks / Xero / Odoo / Excel).

Handles: "$1,234.50", "(500.00)", "1.234,50"?? NO — locale-ambiguous formats are
rejected (never guessed). Supported: thousands comma + dot decimal, parentheses
or trailing/leading minus for negatives, currency symbols, blanks/dashes as zero.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from src.fde.core.money import MoneyError

_CUR = re.compile(r"[\$€£¥₹]|USD|EUR|GBP|INR", re.I)
_OK = re.compile(r"^\d{1,3}(,\d{3})*(\.\d+)?$|^\d+(\.\d+)?$")


def parse_amount(v) -> Decimal:
    """-> Decimal (major units). Raises MoneyError — never returns a guess."""
    if v is None:
        return Decimal(0)
    if isinstance(v, bool):
        raise MoneyError(f"bool is not an amount: {v!r}")
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise MoneyError(f"non-finite amount {v!r}")
        return Decimal(str(v))
    if isinstance(v, Decimal):
        return v
    s = str(v).strip()
    if s in ("", "-", "—", "–", "n/a", "N/A", "NA", "nil", "Nil"):
        return Decimal(0)
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = _CUR.sub("", s).strip()
    if s.endswith("-"):
        neg, s = True, s[:-1].strip()
    if s.startswith("-"):
        neg, s = True, s[1:].strip()
    if s.startswith("+"):
        s = s[1:].strip()
    s = s.replace("\u00a0", "").replace(" ", "")
    if not _OK.match(s):
        raise MoneyError(f"unparseable/ambiguous amount: {v!r}")
    try:
        d = Decimal(s.replace(",", ""))
    except InvalidOperation as e:
        raise MoneyError(f"unparseable amount: {v!r}") from e
    return -d if neg else d


_MINOR_OK = re.compile(r"^\d{1,3}(,\d{3})+$|^\d+$")


def parse_minor_cell(v) -> int:
    """A cell in a column declared '..._minor' must be an INTEGER number of minor units (padding, thousands commas and
    parentheses allowed). '$12.34', '12,34', '12.0' are major-unit-looking values: the unit is ambiguous, so it is an error —
    never silently multiplied by 100 or taken as-is."""
    if v is None:
        return 0
    if isinstance(v, bool):
        raise MoneyError(f"bool is not an amount: {v!r}")
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")) or v != int(v):
            raise MoneyError(f"non-integer value {v!r} in a minor-unit column (unit ambiguous)")
        return int(v)
    s = str(v).strip()
    if s in ("", "-", "n/a", "N/A", "NA", "nil", "Nil"):
        return 0
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    if s.startswith("-"):
        neg, s = True, s[1:].strip()
    if not _MINOR_OK.match(s):
        raise MoneyError(f"minor-unit column holds {v!r}: major-unit-looking or unparseable (unit ambiguous)")
    n = int(s.replace(",", ""))
    return -n if neg else n
