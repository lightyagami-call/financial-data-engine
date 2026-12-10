"""
XLSX reader — uses 6-layer detector, returns polars DataFrame + metadata.
Backward compatible with old signature.
"""

from pathlib import Path
from typing import Any, Optional, Union
import polars as pl
from openpyxl import load_workbook

from src.fde.pipeline.reader.excel_structure import (
    unmerge_fill, extract_title_metadata, is_total_row, is_blank_row,
)
from src.fde.pipeline.reader.detector import detect_header
from src.fde.pipeline.reader.strategy import (
    ReaderStrategy, Confidence, ReaderError,
)


def _make_unique(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for n in names:
        base = n or "col"
        if base in seen:
            seen[base] += 1
            out.append(f"{base}_{seen[base]}")
        else:
            seen[base] = 0
            out.append(base)
    return out


def read_excel(
    path: Union[str, Path],
    sheet: Union[str, int] = 0,
    expected_columns: Optional[list[str]] = None,
    strategy: Optional[ReaderStrategy] = None,
) -> tuple[pl.DataFrame, dict]:
    """
    Read Excel with 6-layer header detection.
    Backward compat: sheet=0 (default) -> multi-sheet probe; sheet='X' or 1 -> forced.
    """
    path = Path(path)

    if strategy is None:
        # Build backward-compatible strategy
        if sheet == 0:
            strategy = ReaderStrategy(
                expected_columns=expected_columns,
                probe_all_sheets=True,
                explicit_sheet=None,
            )
        else:
            strategy = ReaderStrategy(
                expected_columns=expected_columns,
                probe_all_sheets=False,
                explicit_sheet=sheet,
            )

    detection = detect_header(path, strategy)

    if detection.confidence == Confidence.LOW and \
       _CONF_ORDER[strategy.min_confidence_to_proceed] > _CONF_ORDER[detection.confidence]:
        raise ReaderError(
            f"Low-confidence header ({detection.reason}). "
            f"Provide expected_columns or explicit_header_row."
        )

    # Load detected sheet
    wb = load_workbook(path, data_only=True)
    ws = wb[detection.sheet_name]
    grid, _ = unmerge_fill(ws)

    meta_base = {
        "sheet_name": ws.title,
        "merged_ranges": [str(mr) for mr in ws.merged_cells.ranges],
        "confidence": detection.confidence.value,
        "reason": detection.reason,
        "candidates": detection.candidates,
    }

    if not grid:
        return pl.DataFrame(), {
            **meta_base, "header_row": detection.header_row or 0,
            "title_rows": [], "total_rows": [], "blank_rows": [],
            "row_roles": {}, "currency": None, "units": "unit",
            "columns": [], "raw_row_count": 0,
        }

    # Headerless: generate positional columns
    if detection.header_row is None:
        first_row = grid[0]
        non_empty_cols = sum(1 for c in first_row if c is not None and str(c).strip())
        col_names = [f"col_{i}" for i in range(max(non_empty_cols, 1))]
        header_idx = -1
        title_rows_meta = []
    else:
        header_idx = detection.header_row
        header = grid[header_idx]
        last_col = 0
        for i, h in enumerate(header):
            if h is not None and str(h).strip():
                last_col = i
        header = header[: last_col + 1]
        col_names = _make_unique([
            str(h).strip() if h is not None else "col" for h in header
        ])
        title_rows_meta = list(range(header_idx))

    row_roles: dict[int, str] = {}
    title_rows, total_rows, blank_rows, data_rows = [], [], [], []
    for i, row in enumerate(grid):
        if detection.header_row is not None and i < detection.header_row:
            row_roles[i] = "title"; title_rows.append(i)
        elif i == detection.header_row:
            row_roles[i] = "header"
        elif is_blank_row(row):
            row_roles[i] = "blank"; blank_rows.append(i)
        elif is_total_row(row):
            row_roles[i] = "total"; total_rows.append(i)
        else:
            row_roles[i] = "data"; data_rows.append(i)

    records = []
    for i in data_rows:
        row = grid[i]
        rec = {}
        for j, name in enumerate(col_names):
            rec[name] = row[j] if j < len(row) else None
        records.append(rec)

    if not records:
        df = pl.DataFrame(
            {c: [] for c in col_names}, schema={c: pl.Utf8 for c in col_names},
        )
    else:
        try:
            df = pl.DataFrame(records, infer_schema_length=None)
        except Exception:
            for rec in records:
                for k in rec:
                    if rec[k] is not None and not isinstance(rec[k], str):
                        rec[k] = str(rec[k])
            df = pl.DataFrame(records, schema={c: pl.Utf8 for c in col_names})

    meta = {
        **meta_base,
        # additive (v1.1): lets the pipeline reconcile total rows instead of discarding them
        "header_present": header_idx >= 0,
        "data_row_idx": list(data_rows),
        "total_row_data": [
            {"grid_idx": i, "label": _first_text(grid[i]), "values": list(grid[i])}
            for i in total_rows
        ],
        "header_row": header_idx if header_idx >= 0 else 0,
        "title_rows": title_rows,
        "total_rows": total_rows,
        "blank_rows": blank_rows,
        "row_roles": row_roles,
        "raw_row_count": len(grid),
        "columns": col_names,
        **extract_title_metadata(grid, max(header_idx, 0)),
    }
    return df, meta


def _first_text(row) -> str:
    for c in row:
        if isinstance(c, str) and c.strip():
            return c.strip()
    return ""


_CONF_ORDER = {
    Confidence.NONE: 0, Confidence.LOW: 1,
    Confidence.MEDIUM: 2, Confidence.HIGH: 3,
}
