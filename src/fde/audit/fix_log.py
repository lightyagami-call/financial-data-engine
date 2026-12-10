"""
Cell-level fix log — doc §4.9, risk #9.
Har fix ka before/after. No silent drops, no silent guesses.
"""

from pathlib import Path
from pydantic import BaseModel, Field
import polars as pl


class CellFix(BaseModel):
    run_id: str = Field(..., min_length=1)
    source_row: int = Field(..., ge=1)
    source_col: str = Field(..., min_length=1)
    before: str
    after: str
    rule: str = Field(..., min_length=1)
    model_config = {"frozen": True}


def write_cell_fixes(fixes: list[CellFix], out_dir: Path) -> Path:
    """Append-style write: har run ka apna file. Empty bhi likho (proof ke liye)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [f.model_dump() for f in fixes]
    df = pl.DataFrame(rows, schema={
        "run_id": pl.Utf8, "source_row": pl.Int64, "source_col": pl.Utf8,
        "before": pl.Utf8, "after": pl.Utf8, "rule": pl.Utf8,
    })
    path = out_dir / "cell_fixes.parquet"
    df.write_parquet(path)
    return path
