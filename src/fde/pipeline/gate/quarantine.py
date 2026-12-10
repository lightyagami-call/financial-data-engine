"""
Quarantine table — doc §4.9, risk #9.
Rejected/unresolved/unapproved rows ka permanent record. Nothing lost.
"""

import json
from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field
import polars as pl


QuarantineReason = Literal[
    "needs_approval", "unresolved", "rejected", "data_error",
    "bad_period", "sign_conflict",   # added in contract 1.1.0 (fail loud, never guess)
    "unbalanced_entry", "bad_date", "unresolved_customer", "duplicate_invoice",   # 1.2.0
]


class QuarantineRow(BaseModel):
    run_id: str = Field(..., min_length=1)
    source_row: int = Field(..., ge=1)
    source_label: str
    method: str
    top_candidate: Optional[str] = None
    top_score: Optional[float] = None
    candidates: list[dict] = Field(default_factory=list)
    reason: QuarantineReason
    model_config = {"frozen": True}


QUARANTINE_SCHEMA = {
    "run_id": pl.Utf8, "source_row": pl.Int64, "source_label": pl.Utf8,
    "method": pl.Utf8, "top_candidate": pl.Utf8, "top_score": pl.Float64,
    "candidates_json": pl.Utf8, "reason": pl.Utf8,
}


def write_quarantine(rows: list[QuarantineRow], out_dir: Path) -> Path:
    """Empty list bhi likho — khaali file proof hai ('no silent drops')."""
    out_dir.mkdir(parents=True, exist_ok=True)
    data = [
        {
            "run_id": r.run_id,
            "source_row": r.source_row,
            "source_label": r.source_label,
            "method": r.method,
            "top_candidate": r.top_candidate,
            "top_score": r.top_score,
            "candidates_json": json.dumps(r.candidates),
            "reason": r.reason,
        }
        for r in rows
    ]
    df = pl.DataFrame(data, schema=QUARANTINE_SCHEMA)
    path = out_dir / "quarantine.parquet"
    df.write_parquet(path)
    return path
