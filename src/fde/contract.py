"""
Handoff contract v1 — single source of truth.
Forecast engine sirf isi contract ko padhta hai (doc §4.7).

Rules:
- Contract changes only ADDITIVE (doc §4.7).
- Har change pe CONTRACT_VERSION bump karo.
"""

from datetime import date
from typing import Literal, Optional
from pydantic import BaseModel, Field

CONTRACT_VERSION = "1.2.0"  # 1.1: sign_policy/sign_audit/unit_scale/period_basis/currency; 1.2: extensions
Provenance = Literal["synthetic", "real_anonymized", "real_system_demo"]  # real_system_demo: genuine ERP/billing export layout, demo content
SourceType = Literal["pnl", "tb", "bs", "cf", "mrr", "plan", "invoice"]


class ControlTotal(BaseModel):
    """Sheet ke apne total se match (doc §3)."""
    name: str
    expected: float
    actual: float
    passed: bool


class HandoffManifest(BaseModel):
    """Ek run ka complete record. Forecast engine ise padhta hai."""
    run_id: str = Field(..., description="Unique per run. Immutable (doc §2 risk #13).")
    contract_version: str = Field(default=CONTRACT_VERSION)
    engine_version: str
    coa_version: str
    recipe_hash: str
    input_hash: str

    source_type: SourceType
    grain: str
    period_range: tuple[date, date]

    row_counts: dict[str, int]
    control_totals: list[ControlTotal] = Field(default_factory=list)
    checks_passed: dict[str, bool]

    paths: dict[str, str]

    data_provenance: Provenance
    supersedes_run_id: Optional[str] = Field(default=None)

    # --- v1.1.0 (additive) ---
    sign_policy: Optional[str] = Field(default=None, description="as_reported | expense_negative | expense_positive")
    sign_audit: dict[str, int] = Field(default_factory=dict)
    unit_scale: int = Field(default=1, description="Source units multiplier (1_000_000 = 'in millions').")
    period_basis: Literal["single", "per_row"] = Field(default="single")
    currency: Optional[str] = Field(default=None)

    # --- v1.2.0 (additive): per-source-type facts live here, so new phases never churn the core contract ---
    extensions: dict[str, dict] = Field(default_factory=dict)
    entity: Optional[str] = Field(default=None, description="Legal/reporting entity this run belongs to (package gate key).")
    gate: Optional[str] = Field(default=None, description="Run gate verdict at write time: PASS | PASS_WITH_WARNINGS | FAIL.")
