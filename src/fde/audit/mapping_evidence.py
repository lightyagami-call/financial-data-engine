import json
from datetime import date
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


class MappingEvidence(BaseModel):
    source_label: str = Field(..., min_length=1)
    account_code: str = Field(..., min_length=1)
    method: Literal["code", "alias", "alias_prefix", "rule", "fuzzy+approval"]
    score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    approver: Optional[str] = None
    approved_at: Optional[date] = None
    reviewer_signoff: bool = False
    model_config = {"frozen": True}

    @model_validator(mode="after")
    def fuzzy_requires_approver(self):
        if self.method == "fuzzy+approval":
            if not self.approver:
                raise ValueError("fuzzy+approval requires an approver")
            if not self.approved_at:
                raise ValueError("fuzzy+approval requires approved_at")
        return self


def save_recipe(evidence: list[MappingEvidence], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [e.model_dump(mode="json") for e in evidence]
    path.write_text(json.dumps(payload, indent=2, default=str))
    return path


def load_recipe(path: Path) -> list[MappingEvidence]:
    payload = json.loads(path.read_text())
    return [MappingEvidence(**item) for item in payload]
