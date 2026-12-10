"""
Journal line grain — Phase 3 (TB, GL). Doc §4.2.
Debit XOR credit — accounting sanity enforced.
"""

from datetime import date
from pydantic import BaseModel, Field, model_validator


class JournalLine(BaseModel):
    entity: str = Field(..., min_length=1)
    entry_id: str = Field(..., min_length=1)
    posting_date: date
    account_code: str = Field(..., min_length=1)
    debit_minor: int = Field(..., ge=0)
    credit_minor: int = Field(..., ge=0)
    source_row: int = Field(..., ge=1)

    model_config = {"frozen": True}

    @model_validator(mode="after")
    def debit_xor_credit(self):
        d, c = self.debit_minor, self.credit_minor
        if d > 0 and c > 0:
            raise ValueError("Journal line: debit and credit both non-zero")
        if d == 0 and c == 0:
            raise ValueError("Journal line: both debit and credit zero")
        return self
