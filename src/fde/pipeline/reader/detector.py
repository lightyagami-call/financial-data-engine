"""
6-layer header detection — confidence-based routing.

Layer 1: explicit override (HIGH)
Layer 2: expected_columns hint (HIGH)
Layer 3: multi-sheet probe (MEDIUM, best of candidates)
Layer 4: structural heuristic (MEDIUM)
Layer 5: headerless detection (LOW — quarantine)
Layer 6: fail loud (NONE — ReaderError)
"""

from pathlib import Path
from typing import Any, Optional
from openpyxl import load_workbook

from src.fde.pipeline.reader.excel_structure import unmerge_fill
from src.fde.pipeline.reader.strategy import (
    ReaderStrategy, HeaderDetection, Confidence, ReaderError,
)


_CONF_ORDER = {
    Confidence.NONE: 0,
    Confidence.LOW: 1,
    Confidence.MEDIUM: 2,
    Confidence.HIGH: 3,
}


def _resolve_sheets(wb, strategy: ReaderStrategy) -> list[tuple[int, Any]]:
    """Return [(idx, sheet), ...] to probe."""
    if strategy.explicit_sheet is not None:
        try:
            if isinstance(strategy.explicit_sheet, int):
                return [(strategy.explicit_sheet, wb.worksheets[strategy.explicit_sheet])]
            idx = wb.sheetnames.index(strategy.explicit_sheet)
            return [(idx, wb[strategy.explicit_sheet])]
        except (IndexError, KeyError) as e:
            raise ReaderError(f"Sheet not found: {strategy.explicit_sheet}") from e
    if strategy.probe_all_sheets:
        return list(enumerate(wb.worksheets))
    return [(0, wb.worksheets[0])]


def _match_expected(rows: list[list[Any]], expected: list[str]) -> Optional[int]:
    expected_set = {str(e).strip() for e in expected if e}
    if not expected_set:
        return None
    for i, row in enumerate(rows):
        row_strs = {str(c).strip() for c in row if c is not None and str(c).strip()}
        if expected_set.issubset(row_strs):
            return i
    return None


def _heuristic(
    rows: list[list[Any]],
    lookahead: int,
    min_str_ratio: float,
    fully_merged_rows: set[int] | None = None,
) -> tuple[Optional[int], Confidence]:
    """Pass 1: string-majority row + lookahead numeric. Pass 2: all short strings.
    Skips fully-merged title rows (never header candidates)."""
    fully_merged_rows = fully_merged_rows or set()
    for i in range(min(20, len(rows) - 1)):
        if i in fully_merged_rows:
            continue
        row = rows[i]
        non_empty = [c for c in row if c is not None and str(c).strip()]
        if len(non_empty) < 2:
            continue
        str_ratio = sum(1 for c in non_empty if isinstance(c, str)) / len(non_empty)
        if str_ratio < min_str_ratio:
            continue
        for j in range(1, min(lookahead + 1, len(rows) - i)):
            next_row = rows[i + j]
            if any(isinstance(c, (int, float)) for c in next_row if c is not None):
                return i, Confidence.MEDIUM
    for i in range(min(20, len(rows))):
        if i in fully_merged_rows:
            continue
        row = rows[i]
        non_empty = [c for c in row if c is not None and str(c).strip()]
        if len(non_empty) < 2:
            continue
        if all(isinstance(c, str) and len(str(c).strip()) <= 30 for c in non_empty):
            return i, Confidence.MEDIUM
    return None, Confidence.NONE


def _is_headerless(grid: list[list[Any]], min_str_ratio: float) -> bool:
    """Row 0 NOT string-majority → likely data, no header."""
    if not grid or not grid[0]:
        return False
    non_empty = [c for c in grid[0] if c is not None and str(c).strip()]
    if len(non_empty) < 2:
        return False
    str_ratio = sum(1 for c in non_empty if isinstance(c, str)) / len(non_empty)
    return str_ratio < min_str_ratio


def detect_header(path: Path | str, strategy: Optional[ReaderStrategy] = None) -> HeaderDetection:
    """Run the 6-layer strategy. Raises ReaderError on NONE confidence."""
    strategy = strategy or ReaderStrategy()
    path = Path(path)
    if not path.exists():
        raise ReaderError(f"File not found: {path}")

    wb = load_workbook(path, data_only=True)
    sheets = _resolve_sheets(wb, strategy)
    candidates: list[HeaderDetection] = []

    for sheet_idx, sheet_obj in sheets:
        grid, fully_merged_rows = unmerge_fill(sheet_obj)
        if not grid:
            continue

        # Layer 1: explicit override
        if strategy.explicit_header_row is not None:
            candidates.append(HeaderDetection(
                header_row=strategy.explicit_header_row,
                sheet_name=sheet_obj.title,
                sheet_index=sheet_idx,
                confidence=Confidence.HIGH,
                reason="explicit_override",
            ))
            break  # only the resolved sheet matters

        # Layer 2: expected_columns
        if strategy.expected_columns:
            idx = _match_expected(grid, strategy.expected_columns)
            if idx is not None:
                candidates.append(HeaderDetection(
                    header_row=idx,
                    sheet_name=sheet_obj.title,
                    sheet_index=sheet_idx,
                    confidence=Confidence.HIGH,
                    reason="expected_columns_match",
                ))
                continue

        # Layer 4: structural heuristic
        idx, conf = _heuristic(
            grid, strategy.heuristic_lookahead,
            strategy.heuristic_min_string_ratio, fully_merged_rows,
        )
        if idx is not None and conf != Confidence.NONE:
            candidates.append(HeaderDetection(
                header_row=idx,
                sheet_name=sheet_obj.title,
                sheet_index=sheet_idx,
                confidence=conf,
                reason="structural_heuristic",
            ))
            continue

        # Layer 5: headerless
        if strategy.allow_headerless and _is_headerless(
            grid, strategy.heuristic_min_string_ratio,
        ):
            candidates.append(HeaderDetection(
                header_row=None,
                sheet_name=sheet_obj.title,
                sheet_index=sheet_idx,
                confidence=Confidence.LOW,
                reason="headerless_detected",
            ))

    # Layer 6: fail loud
    if not candidates:
        raise ReaderError(
            "Header detection failed on all sheets. "
            "Provide ReaderStrategy(expected_columns=...) or explicit_header_row."
        )

    # Ambiguity: multiple HIGH matches across sheets -> downgrade to MEDIUM
    high = [c for c in candidates if c.confidence == Confidence.HIGH]
    if len(high) > 1:
        best = high[0]
        best.confidence = Confidence.MEDIUM
        best.reason = "ambiguous_multiple_high_sheets"
    else:
        best = max(candidates, key=lambda c: _CONF_ORDER[c.confidence])

    best.candidates = [
        {"sheet_index": c.sheet_index, "sheet_name": c.sheet_name,
         "header_row": c.header_row, "confidence": c.confidence.value,
         "reason": c.reason}
        for c in candidates
    ]
    return best
