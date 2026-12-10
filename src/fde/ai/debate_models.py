"""Debate schema — Critic + Judge for critical Diagnostician decisions."""
from typing import Literal, Optional
from pydantic import BaseModel, Field

from src.fde.ai.diagnosis_models import Diagnosis, DiagnosisAttempt


DebateTrigger = Literal[
    "low_confidence",       # Diagnostician confidence < threshold
    "identity_failure",     # A=L+E fail (high stakes)
    "high_dollar_variance", # $ impact > threshold
    "unresolved_failure",   # Diagnostician returned failure, not diagnosis
]


class CriticConcern(BaseModel):
    severity: Literal["minor", "major", "critical"]
    concern: str = Field(..., min_length=10, max_length=300)
    evidence: str = Field(..., min_length=5, max_length=300)


class CriticReview(BaseModel):
    """Critic's review of proposer's diagnosis."""
    proposer_diagnosis_summary: str = Field(..., max_length=500)
    concerns: list[CriticConcern] = Field(default_factory=list, max_length=5)
    overall_assessment: Literal["sound", "questionable", "flawed"] = "sound"
    confidence: float = Field(..., ge=0.0, le=1.0)


class JudgeVerdict(BaseModel):
    """Judge's final decision."""
    decision: Literal["accept_proposer", "revise", "reject_all"]
    final_diagnosis: Optional[Diagnosis] = None
    reasoning: str = Field(..., min_length=20, max_length=600)
    confidence: float = Field(..., ge=0.0, le=1.0)


class DebateBudget(BaseModel):
    per_debate_cap_usd: float = 0.20
    per_run_cap_usd: float = 0.50
    timeout_seconds: int = 45


class DebateResult(BaseModel):
    """Full debate output."""
    triggered: bool
    trigger_reason: Optional[DebateTrigger] = None
    fallback_to_single_agent: bool = False

    # Proposer (existing Diagnostician)
    proposer: Optional[Diagnosis] = None

    # Debate
    critic: Optional[CriticReview] = None
    judge: Optional[JudgeVerdict] = None

    # Final
    final_diagnosis: Optional[Diagnosis] = None

    # Cost & observability
    total_cost_usd: float = 0.0
    proposer_cost_usd: float = 0.0
    critic_cost_usd: float = 0.0
    judge_cost_usd: float = 0.0
    elapsed_seconds: float = 0.0

    def summary(self) -> str:
        if not self.triggered:
            return "Debate not triggered (single agent answer)"
        if self.fallback_to_single_agent:
            return f"Debate skipped (fallback to proposer): cost limit / timeout / failure"
        return (
            f"Debate complete: decision={self.judge.decision if self.judge else 'N/A'}, "
            f"cost=${self.total_cost_usd:.4f}, elapsed={self.elapsed_seconds:.1f}s"
        )
