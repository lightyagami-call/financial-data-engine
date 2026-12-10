"""Triage schema — 4 issue types, evidence mandatory, human approval."""
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


IssueType = Literal["mapping_miss", "data_quality", "standard_change", "engine_bug", "unknown"]


class TriageEvidence(BaseModel):
    claim: str = Field(..., min_length=5, max_length=300)
    source: Literal["quarantine", "factsheet", "coa", "trace", "fuzzy"]
    value: str = Field(..., max_length=300)


class TriageEntry(BaseModel):
    """One quarantine row triaged."""
    row_id: int = Field(..., ge=1)
    source_label: str = Field(..., min_length=1, max_length=200)
    issue_type: IssueType
    root_cause: str = Field(..., min_length=10, max_length=500)
    evidence: list[TriageEvidence] = Field(..., min_length=1)
    suggested_action: str = Field(..., min_length=10, max_length=500)
    confidence: float = Field(..., ge=0.0, le=1.0)
    cannot_determine: bool = False
    requires_human_review: bool = True

    @model_validator(mode="after")
    def unknown_requires_low_conf(self):
        if self.issue_type == "unknown" and self.confidence > 0.5:
            raise ValueError("unknown issue_type requires confidence <= 0.5")
        if self.cannot_determine and self.confidence > 0.5:
            raise ValueError("cannot_determine requires confidence <= 0.5")
        return self


class TriageReport(BaseModel):
    run_id: str
    total_quarantined: int
    entries: list[TriageEntry]

    @property
    def stats(self) -> dict:
        by_type: dict[str, int] = {}
        for e in self.entries:
            by_type[e.issue_type] = by_type.get(e.issue_type, 0) + 1
        return {
            "total": len(self.entries),
            "by_type": by_type,
            "avg_confidence": round(
                sum(e.confidence for e in self.entries) / len(self.entries), 3
            ) if self.entries else 0.0,
            "human_review_required": sum(1 for e in self.entries if e.requires_human_review),
        }
