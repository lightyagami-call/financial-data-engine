"""
Excel structure utilities — merged cells, row classification, title metadata.
"""

from typing import Any
from openpyxl.worksheet.worksheet import Worksheet


def unmerge_fill(ws: Worksheet) -> tuple[list[list[Any]], set[int]]:
    """
    Return (grid, fully_merged_rows).
    fully_merged_rows = rows jahan ek single multi-col merge saare non-empty
    cells ko cover karti hai -> title row hai, header NAHI ho sakti.
    """
    if ws.max_row < 1 or ws.max_column < 1:
        return [], set()

    # RAW grid pehle (merge expand se PEHLE) — warna duplicate values sab jagah hongi
    grid = [
        [c.value for c in row]
        for row in ws.iter_rows(
            min_row=1, max_row=ws.max_row,
            min_col=1, max_col=ws.max_column,
        )
    ]

    # Detect fully-merged rows on RAW grid
    fully_merged_rows: set[int] = set()
    for mr in ws.merged_cells.ranges:
        if mr.min_row != mr.max_row:
            continue  # multi-row merges — separate concern
        row_idx = mr.min_row - 1
        if row_idx >= len(grid):
            continue
        row = grid[row_idx]
        has_outside = any(
            c is not None and str(c).strip()
            for i, c in enumerate(row)
            if i < (mr.min_col - 1) or i > (mr.max_col - 1)
        )
        spans_multi_col = (mr.max_col - mr.min_col) >= 1
        if spans_multi_col and not has_outside:
            fully_merged_rows.add(row_idx)

    # Now expand merges (fill top-left value across range)
    for mr in ws.merged_cells.ranges:
        if mr.min_row - 1 >= len(grid) or mr.min_col - 1 >= len(grid[0]):
            continue
        tl = grid[mr.min_row - 1][mr.min_col - 1]
        for r in range(mr.min_row - 1, min(mr.max_row, len(grid))):
            for c in range(mr.min_col - 1, min(mr.max_col, len(grid[0]))):
                grid[r][c] = tl

    return grid, fully_merged_rows


def extract_title_metadata(rows: list[list[Any]], header_row: int) -> dict:
    text = " ".join(
        str(c) for row in rows[:header_row] for c in row if c is not None
    ).lower()
    currency = None
    if any(t in text for t in ["inr", "₹", "rupee"]):
        currency = "INR"
    elif "$" in text or "usd" in text:
        currency = "USD"
    units = "unit"
    if "thousand" in text:
        units = "thousand"
    elif "lakh" in text or "lac" in text:
        units = "lakh"
    elif "crore" in text:
        units = "crore"
    return {"currency": currency, "units": units, "title_text": text[:200]}


def is_total_row(row: list[Any]) -> bool:
    for c in row:
        if c is None:
            continue
        s = str(c).strip().lower()
        if s in ("total", "subtotal", "grand total", "sum"):
            return True
        if s.startswith("total ") or s.startswith("grand total"):
            return True
    return False


def is_blank_row(row: list[Any]) -> bool:
    return all(c is None or str(c).strip() == "" for c in row)
