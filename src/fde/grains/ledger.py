"""
Ledger line grain — Phase 1 (P&L), Phase 2 (BS/CF).
Canonical grain definition: doc §4.2.
"""

from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, field_validator


class LedgerLine(BaseModel):
    entity: str = Field(..., min_length=1)
    period: date
    account_code: str = Field(..., min_length=1)
    amount_minor: int
    measure_type: Literal["flow", "balance"]
    source_row: int = Field(..., ge=1)

    model_config = {"frozen": True}

    @field_validator("amount_minor", mode="before")
    @classmethod
    def reject_float(cls, v):
        if isinstance(v, float):
            raise ValueError("amount_minor must be int (minor units), not float")
        return v

    @field_validator("account_code")
    @classmethod
    def strip_code(cls, v: str) -> str:
        return v.strip()
