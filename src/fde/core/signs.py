"""Sign policy — the architectural answer to "is an expense negative or positive?".

Canonical ledger convention (documented, enforced):
    revenue & expense classes are stored as NATURAL-POSITIVE magnitudes.
    subtotal / other / balance classes are stored as reported.

Source files disagree: some show expenses as (4,000), some as 4,000, and messy
files mix both in one column. A single global flip would corrupt half the rows,
so the policy is DECLARED per run and every disagreement is surfaced:

    as_reported       legacy: no change. Sign mix is still AUDITED and warned.
    expense_negative  source shows expenses as negatives -> flip to natural-positive.
    expense_positive  source shows expenses as positives -> keep.

Under a declared convention, a row that contradicts it is NOT guessed — it is
quarantined as ``sign_conflict`` unless a reviewer approved an override
(``sign_overrides[label] = "flip" | "keep"``). Revenue is expected positive in
both conventions; a negative revenue row is a ``sign_conflict`` (credit note /
reversal) that a human decides.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

SignPolicy = Literal["as_reported", "expense_negative", "expense_positive"]
STRICT_CLASSES = ("revenue", "expense")


@dataclass
class SignDecision:
    amount_minor: Optional[int]          # None => quarantine
    action: Literal["kept", "flipped", "conflict", "n/a"]
    note: str = ""


@dataclass
class SignAudit:
    kept: int = 0
    flipped: int = 0
    conflicts: int = 0
    overridden: int = 0
    mixed_classes: list = field(default_factory=list)   # classes seen with both signs

    def as_dict(self) -> dict:
        return {"kept": self.kept, "flipped": self.flipped,
                "conflicts": self.conflicts, "overridden": self.overridden,
                "mixed_sign_classes": len(self.mixed_classes)}


def apply_sign_policy(
    amount_minor: int,
    account_class: str,
    policy: SignPolicy,
    override: Optional[str] = None,
) -> SignDecision:
    if account_class not in STRICT_CLASSES or policy == "as_reported" or amount_minor == 0:
        return SignDecision(amount_minor, "n/a")

    if override == "flip":
        return SignDecision(-amount_minor, "flipped", "approved override")
    if override == "keep":
        return SignDecision(amount_minor, "kept", "approved override")

    if account_class == "expense":
        if policy == "expense_negative":
            if amount_minor < 0:  # nomutate: amount 0 returned earlier, so < 0 and < 1 are equivalent
                return SignDecision(-amount_minor, "flipped")
            return SignDecision(None, "conflict", "expense shown positive under expense_negative")
        if policy == "expense_positive":
            if amount_minor > 0:
                return SignDecision(amount_minor, "kept")
            return SignDecision(None, "conflict", "expense shown negative under expense_positive")
    if account_class == "revenue":
        if amount_minor > 0:
            return SignDecision(amount_minor, "kept")
        return SignDecision(None, "conflict", "negative revenue (credit note / reversal?)")
    return SignDecision(amount_minor, "n/a")


def audit_sign_mix(rows: list[tuple[str, int]]) -> list[str]:
    """rows = [(account_class, amount_minor)] — classes where both signs co-exist."""
    seen: dict[str, set] = {}
    for cls, amt in rows:
        if cls in STRICT_CLASSES and amt != 0:
            seen.setdefault(cls, set()).add(amt > 0)  # nomutate: the set holds {True, False} either way; only its size is used
    return sorted(c for c, s in seen.items() if len(s) == 2)
