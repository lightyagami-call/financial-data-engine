"""Diagnosis schema — Pydantic enforced. Failure is explicit, never silent."""
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


class Evidence(BaseModel):
    claim: str = Field(..., min_length=5, max_length=300)
    source: Literal["factsheet", "trace", "coa", "source_file"]
    value: str = Field(..., max_length=200)


class Diagnosis(BaseModel):
    """Structured diagnosis. LLM must fill this schema or output rejected."""
    failure: str = Field(..., min_length=5, max_length=200)
    root_cause: str = Field(..., min_length=10, max_length=500)
    evidence: list[Evidence] = Field(..., min_length=1, max_length=10)
    suggested_fix: str = Field(..., min_length=10, max_length=500)
    confidence: float = Field(..., ge=0.0, le=1.0)
    cannot_determine: bool = False

    @model_validator(mode="after")
    def no_confidence_if_unsure(self):
        if self.cannot_determine and self.confidence > 0.5:
            raise ValueError("cannot_determine=True requires confidence <= 0.5")
        return self


FailureReason = Literal[
    "empty_input",        # facts=None (Guardian empty ledger)
    "no_failed_check",    # Guardian PASS, nothing to diagnose
    "llm_call_failed",    # Network/API error
    "llm_json_parse",     # LLM returned non-JSON
    "llm_schema_reject",  # LLM JSON didn't match Diagnosis schema
    "all_retries_failed", # Both attempts failed
    "budget_exceeded",    # Per-diagnosis budget cap hit
]


class DiagnosisFailure(BaseModel):
    """Explicit failure — NEVER returns None silently."""
    reason: FailureReason
    raw_llm_output: str = ""
    validation_error: str = ""
    stage: str = ""
    retry_attempted: bool = False
    retry_succeeded: bool = False


class DiagnosisAttempt(BaseModel):
    """One LLM attempt (full audit trail)."""
    attempt_num: int = Field(..., ge=1)
    llm_output: str = ""
    pydantic_error: Optional[str] = None
    cost_usd: float = 0.0
    success: bool = False


class DiagnosisResult(BaseModel):
    """Full result. Either diagnosis OR failure. Never neither."""
    diagnosis: Optional[Diagnosis] = None
    failure: Optional[DiagnosisFailure] = None
    attempts: list[DiagnosisAttempt] = Field(default_factory=list)
    total_cost_usd: float = 0.0
    verification_passed: bool = False
    verification_notes: list[str] = Field(default_factory=list)
    human_review_required: bool = False

    @model_validator(mode="after")
    def either_diagnosis_or_failure(self):
        if self.diagnosis is None and self.failure is None:
            raise ValueError("DiagnosisResult must have either diagnosis or failure")
        if self.diagnosis is not None and self.failure is not None:
            raise ValueError("DiagnosisResult cannot have both diagnosis and failure")
        return self

    @property
    def is_success(self) -> bool:
        return self.diagnosis is not None

    @property
    def llm_cost_usd(self) -> float:
        """Backward-compat alias for total_cost_usd."""
        return self.total_cost_usd


class RetryPolicy(BaseModel):
    max_attempts: int = Field(default=2, ge=1, le=3)
    budget_per_diagnosis_usd: float = Field(default=0.001, gt=0)
