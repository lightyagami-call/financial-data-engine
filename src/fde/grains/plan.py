"""
Plan line grain — Phase 5 (budget). Doc §4.2.
Amount negative allowed (variance analysis).
"""

from datetime import date
from pydantic import BaseModel, Field


class PlanLine(BaseModel):
    entity: str = Field(..., min_length=1)
    scenario: str = Field(..., min_length=1, description="base, conservative, etc.")
    period: date
    account_code: str = Field(..., min_length=1, description="Account OR KPI code.")
    amount_minor: int
    source_row: int = Field(..., ge=1)

    model_config = {"frozen": True}
