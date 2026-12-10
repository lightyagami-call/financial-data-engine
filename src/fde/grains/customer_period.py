"""
Customer period grain — Phase 4 (MRR, customers). Doc §4.2.
customer_key resolved ID hai, raw name kabhi nahi (doc §2 risk #6).
"""

from datetime import date
from typing import Literal
from pydantic import BaseModel, Field


class CustomerPeriod(BaseModel):
    entity: str = Field(..., min_length=1)
    customer_key: str = Field(..., min_length=1)
    period: date
    mrr_minor: int = Field(..., ge=0, description="MRR non-negative (minor units).")
    movement: Literal["new", "expansion", "contraction", "churn", "reactivation", "flat"]
    source_row: int = Field(..., ge=1)

    model_config = {"frozen": True}
