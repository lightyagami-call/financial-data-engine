"""COA Draft schema — Pydantic enforced. Draft never auto-applied."""
from typing import Literal, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field, model_validator


class COADraftEvidence(BaseModel):
    """Single evidence claim. Must be verifiable."""
    claim: str = Field(..., min_length=5, max_length=300)
    source: Literal["existing_coa", "pattern_match", "reasoning", "fuzzy"]
    value: str = Field(..., max_length=200)


class COADraftEntry(BaseModel):
    """
    One label → account code suggestion.
    LLM fills this. Human reviews before promotion.
    """
    source_label: str = Field(..., min_length=1, max_length=200)
    suggested_code: Optional[str] = Field(default=None, max_length=20)
    suggested_name: Optional[str] = Field(default=None, max_length=200)
    method: Literal["exact", "alias", "fuzzy", "llm", "unresolved"]
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence: list[COADraftEvidence] = Field(..., min_length=1)
    cannot_determine: bool = False

    @model_validator(mode="after")
    def confidence_matches_method(self):
        """Cannot-determine must have low confidence."""
        if self.cannot_determine and self.confidence > 0.5:
            raise ValueError("cannot_determine=True requires confidence <= 0.5")
        if self.method == "exact" and self.confidence < 0.95:
            raise ValueError("exact match must have confidence >= 0.95")
        return self


class COADraft(BaseModel):
    """
    Full draft. Status gates human review workflow.
    Pipeline ONLY reads status='approved' files.
    """
    source_file: str
    version: str
    status: Literal["draft", "reviewed", "approved"]
    existing_coa_version: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    entries: list[COADraftEntry]

    @property
    def stats(self) -> dict:
        total = len(self.entries)
        resolved = sum(1 for e in self.entries if e.suggested_code and not e.cannot_determine)
        unresolved = sum(1 for e in self.entries if e.cannot_determine or not e.suggested_code)
        avg_conf = (
            sum(e.confidence for e in self.entries) / total if total else 0.0
        )
        return {
            "total": total,
            "resolved": resolved,
            "unresolved": unresolved,
            "avg_confidence": round(avg_conf, 3),
        }
