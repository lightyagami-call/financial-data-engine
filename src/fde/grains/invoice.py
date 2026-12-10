"""
Invoice line grain — Phase 6 (billing). Doc §4.2.
Every invoice must resolve to a customer (doc §4.4).
"""

from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, model_validator


class InvoiceLine(BaseModel):
    entity: str = Field(..., min_length=1)
    invoice_id: str = Field(..., min_length=1)
    customer_key: str = Field(..., min_length=1)
    issue_date: date
    due_date: date
    amount_minor: int = Field(..., ge=0)
    tax_minor: int = Field(..., ge=0)
    currency: str = Field(..., min_length=3, max_length=3, description="ISO 4217.")
    status: Literal["draft", "sent", "paid", "overdue", "void"]
    doc_type: Literal["invoice", "credit_note"] = "invoice"   # additive; amounts are magnitudes, credit notes reduce AR
    source_row: int = Field(..., ge=1)

    model_config = {"frozen": True}

    @model_validator(mode="after")
    def due_after_issue(self):
        if self.due_date < self.issue_date:
            raise ValueError("due_date cannot be before issue_date")
        return self
