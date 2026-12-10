"""
Individual cleaning rules — doc §3 cleaner.
Har rule: (value) -> (new_value, applied_bool).
Order matters: currency pehle, phir paren, phir suffix, phir comma.
"""

import re
from typing import Any

CURRENCY_SYMBOLS = "$€£₹¥"


def rule_currency_strip(value: Any) -> tuple[Any, bool]:
    """'$1,234' → '1,234' (comma next rule handle karega)."""
    if not isinstance(value, str):
        return value, False
    s = value.strip()
    if not s or s[0] not in CURRENCY_SYMBOLS:
        return value, False
    cleaned = re.sub(r"[$€£₹¥]", "", s).strip()
    return cleaned, True


def rule_paren_negative(value: Any) -> tuple[Any, bool]:
    """'(500)' → -500.0; '(1,234.56)' → -1234.56."""
    if not isinstance(value, str):
        return value, False
    m = re.fullmatch(r"\(\s*([\d,]+(?:\.\d+)?)\s*\)", value.strip())
    if not m:
        return value, False
    try:
        return -float(m.group(1).replace(",", "")), True
    except ValueError:
        return value, False


def rule_ref_error(value: Any) -> tuple[Any, bool]:
    """'#REF!' / '#N/A!' / '#DIV/0!' → None."""
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("#") and s.endswith("!"):
            return None, True
        if s in ("#N/A", "#DIV/0", "#VALUE!", "#NAME?"):
            return None, True
    return value, False


def rule_lakh_thousand(value: Any) -> tuple[Any, bool]:
    """'12 lakh' → 1_200_000.0; '5k' → 5000.0; '1.5 crore' → 15_000_000.0."""
    if not isinstance(value, str):
        return value, False
    m = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)\s*(k|thousand|lakh|lac|cr|crore|m|million)\s*",
        value.strip().lower(),
    )
    if not m:
        return value, False
    mult = {
        "k": 1_000, "thousand": 1_000,
        "lakh": 100_000, "lac": 100_000,
        "cr": 10_000_000, "crore": 10_000_000,
        "m": 1_000_000, "million": 1_000_000,
    }[m.group(2)]
    return float(m.group(1)) * mult, True


def rule_comma_strip(value: Any) -> tuple[Any, bool]:
    """'1,234.56' → 1234.56 (Indian + Western dono)."""
    if not isinstance(value, str):
        return value, False
    s = value.strip()
    if "," not in s:
        return value, False
    try:
        return float(s.replace(",", "")), True
    except ValueError:
        return value, False
