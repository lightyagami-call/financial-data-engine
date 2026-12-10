"""Money primitives — Decimal only, never binary float arithmetic.

Why: the original pipeline did ``int(round(float(x) * 100))``. Binary floats
cannot represent 1.005 exactly (it becomes 100.49999...), so a value could be
off by one minor unit, silently. Here every amount goes through ``Decimal`` built
from ``str(value)`` (shortest round-trip repr) and is rounded HALF_UP, which is
the accounting convention.

Contract: ``to_minor`` returns an ``int`` number of minor units (cents).
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Union

Number = Union[int, float, str, Decimal]


CURRENCY_EXPONENT = {"JPY": 0, "KRW": 0, "VND": 0, "BHD": 3, "KWD": 3, "OMR": 3}


class MoneyError(ValueError):
    """Raised when a value cannot be represented as money. Never swallowed."""


def exponent_for(currency: str | None) -> int:
    return CURRENCY_EXPONENT.get((currency or "").upper(), 2)


def to_decimal(value: Number) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise MoneyError(f"bool is not an amount: {value!r}")
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise MoneyError(f"non-finite amount: {value!r}")
        return Decimal(str(value))  # shortest repr: 1.005 -> Decimal('1.005')
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        try:
            return Decimal(s)
        except InvalidOperation as e:
            raise MoneyError(f"unparseable amount: {value!r}") from e
    raise MoneyError(f"unsupported amount type {type(value).__name__}: {value!r}")


def to_minor(value: Number, unit_scale: int = 1, currency: str | None = "USD") -> int:
    """Major units (optionally x unit_scale, e.g. 1_000_000 for 'in millions') -> minor int."""
    if unit_scale < 1:
        raise MoneyError("unit_scale must be >= 1")
    exp = exponent_for(currency)
    d = to_decimal(value) * Decimal(unit_scale) * (Decimal(10) ** exp)
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))  # nomutate: Decimal(1)==Decimal(2) for quantize (both exponent 0)


def from_minor(minor: int, currency: str | None = "USD") -> Decimal:
    return Decimal(minor) / (Decimal(10) ** exponent_for(currency))
