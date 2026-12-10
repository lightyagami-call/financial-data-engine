"""Strict period/date parsing — fail loud, never guess.

The original pipeline did ``except Exception: pass`` and silently booked an
unparseable row into the run's default period. And the TB reader tried
DD/MM before MM/DD, so ``03/04/2026`` was silently read as 3 April even for a
US file. Here ambiguity is an ERROR unless the caller declares ``date_order``.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from typing import Literal, Optional

DateOrder = Literal["DMY", "MDY", "YMD"]


class PeriodError(ValueError):
    """Unparseable or ambiguous period/date. The row must be quarantined, not guessed."""


_ISO = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_SLASH = re.compile(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$")
_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})
_DMY_NAME = re.compile(r"^(\d{1,2})[\s\-/.]+([A-Za-z]{3,9})[\s\-/.,]+(\d{4})$")      # 05 Jan 2025
_MDY_NAME = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})$")             # Jan 5, 2025
_MON_YEAR = re.compile(r"^([A-Za-z]{3,9})[\s\-/.,']*((?:19|20)?\d{2})$")


def _mk(y: int, m: int, d: int, raw) -> date:
    try:
        return date(y, m, d)
    except ValueError as e:
        raise PeriodError(f"invalid calendar date {raw!r}: {e}") from e


def month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def parse_period(value, date_order: Optional[DateOrder] = None) -> date:
    """date | datetime | 'YYYY-MM-DD' | 'Jan-26' | 'January 2026' | 'DD/MM/YYYY' (if declared/unambiguous).

    Month-name periods ('Jan-26') resolve to MONTH END (documented convention).
    """
    if value is None:
        raise PeriodError("period is empty")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        raise PeriodError("period is empty")

    m = _ISO.match(s)
    if m:
        return _mk(int(m[1]), int(m[2]), int(m[3]), s)

    m = _DMY_NAME.match(s)
    if m and m[2].lower() in _MONTHS:
        return _mk(int(m[3]), _MONTHS[m[2].lower()], int(m[1]), s)
    m = _MDY_NAME.match(s)
    if m and m[1].lower() in _MONTHS:
        return _mk(int(m[3]), _MONTHS[m[1].lower()], int(m[2]), s)

    m = _MON_YEAR.match(s)
    if m and m[1].lower() in _MONTHS:
        yy = int(m[2])
        year = yy + 2000 if yy < 100 else yy  # nomutate: regex yields 2- or 4-digit years, so yy is never 100
        return month_end(year, _MONTHS[m[1].lower()])

    m = _SLASH.match(s)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        if date_order == "DMY":
            return _mk(y, b, a, s)
        if date_order == "MDY":
            return _mk(y, a, b, s)
        if a > 12 and b <= 12:  # nomutate: with b == 13 both parts are invalid and the same PeriodError type is raised either way
            return _mk(y, b, a, s)       # unambiguous: first part must be the day
        if b > 12 and a <= 12:  # nomutate: b == 13 raises the same PeriodError either way  # nomutate: a == 13 with b > 12 is invalid either way (same PeriodError type)
            return _mk(y, a, b, s)       # unambiguous: second part must be the day
        if a == b:
            return _mk(y, a, b, s)       # same either way
        raise PeriodError(
            f"ambiguous date {s!r}: could be DD/MM or MM/DD. Declare date_order='DMY' or 'MDY'."
        )
    raise PeriodError(f"unrecognised period/date format: {value!r}")
