"""
Row-disposition table — doc §4.9, risk #9.
Har source row ko ek disposition milta hai. Kuch bhi gayab nahi.
"""

from pathlib import Path
from typing import Literal, Optional
from pydantic import BaseModel, Field
import polars as pl


Disposition = Literal["detail", "total", "derived", "section", "title", "blank"]


class RowDisposition(BaseModel):
    run_id: str = Field(..., min_length=1)
    source_row: int = Field(..., ge=1)
    disposition: Disposition
    reason: Optional[str] = None
    model_config = {"frozen": True}


def write_row_disposition(rows: list[RowDisposition], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = [r.model_dump() for r in rows]
    df = pl.DataFrame(data, schema={
        "run_id": pl.Utf8, "source_row": pl.Int64,
        "disposition": pl.Utf8, "reason": pl.Utf8,
    })
    path = out_dir / "row_disposition.parquet"
    df.write_parquet(path)
    return path
