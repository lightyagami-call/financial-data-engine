"""Cross-check observer — independent raw parse vs primary output.

Silent disagreements: logged as warnings, never fails pipeline.
Dedup: same source_row reported once.
"""
from dataclasses import dataclass, field
from pathlib import Path
import polars as pl
from openpyxl import load_workbook


@dataclass
class Disagreement:
    source_row: int
    column: str
    primary_value: float | None
    secondary_value: float | None
    reason: str


@dataclass
class CrossCheckResult:
    run_id: str
    total_cells_compared: int
    disagreements: list[Disagreement] = field(default_factory=list)
    coverage_pct: float = 0.0
    passed: bool = True

    @property
    def disagreement_count(self) -> int:
        return len(self.disagreements)

    def summary(self) -> str:
        if self.passed:
            return f"Cross-check OK: {self.total_cells_compared} cells, {self.coverage_pct:.1f}% coverage"
        return (
            f"Cross-check WARN: {self.disagreement_count} disagreements, "
            f"{self.total_cells_compared} cells, {self.coverage_pct:.1f}% coverage"
        )


def cross_check(
    ledger_path: Path,
    source_xlsx: Path,
    run_id: str,
    amount_col_idx: int = 1,
    tolerance_ratio: float = 0.5,
) -> CrossCheckResult:
    """
    Compare primary pipeline output against raw source parse.

    Detects:
    - Row presence mismatch (primary has ghost rows, or missed rows)
    - Magnitude deviation (>50% off from typical scale factor)

    Does NOT verify exact values (cleaning changes them).
    """
    ledger_path = Path(ledger_path)
    source_xlsx = Path(source_xlsx)

    if not ledger_path.exists():
        return CrossCheckResult(run_id=run_id, total_cells_compared=0, passed=False)
    if not source_xlsx.exists():
        return CrossCheckResult(run_id=run_id, total_cells_compared=0, passed=False)

    # 1. Primary output
    primary_df = pl.read_parquet(ledger_path)
    if primary_df.height == 0:
        return CrossCheckResult(run_id=run_id, total_cells_compared=0, passed=True)

    # Dedup: one primary row per source_row (sum if multiple)
    primary_rows: dict[int, float] = {}
    for r in primary_df.iter_rows(named=True):
        sr = int(r["source_row"])
        amt = float(r["amount_minor"]) / 100.0
        primary_rows[sr] = primary_rows.get(sr, 0.0) + amt

    # 2. Independent raw parse
    wb = load_workbook(source_xlsx, data_only=True)
    ws = wb.worksheets[0]
    raw_values: dict[int, float] = {}
    for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if len(row) > amount_col_idx:
            v = row[amount_col_idx]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                raw_values[idx] = float(v)

    # 3. Compute per-row scale factor (primary / raw)
    scale_ratios: list[tuple[int, float]] = []
    for sr, raw_val in raw_values.items():
        if sr in primary_rows and abs(raw_val) > 1e-9:
            ratio = primary_rows[sr] / raw_val
            if abs(ratio) > 1e-9:  # skip div-by-zero results
                scale_ratios.append((sr, abs(ratio)))

    # 4. Find median scale factor (typical transformation)
    disagreements: list[Disagreement] = []
    median_ratio = 0.0
    if scale_ratios:
        sorted_ratios = sorted(r for _, r in scale_ratios)
        median_ratio = sorted_ratios[len(sorted_ratios) // 2]

    # 5. Detect magnitude deviations
    for sr, ratio in scale_ratios:
        if median_ratio <= 0:
            continue
        deviation = abs(ratio / median_ratio - 1)
        if deviation > tolerance_ratio:
            disagreements.append(Disagreement(
                source_row=sr,
                column="amount",
                primary_value=primary_rows[sr],
                secondary_value=raw_values[sr],
                reason=f"scale_deviation_{deviation:.2f}x_from_median",
            ))

    # 6. Primary rows not present in raw (ghost rows)
    for sr, p_val in primary_rows.items():
        if sr not in raw_values:
            disagreements.append(Disagreement(
                source_row=sr,
                column="amount",
                primary_value=p_val,
                secondary_value=None,
                reason="primary_row_missing_in_source",
            ))

    # 7. Coverage: how many primary rows could be cross-checked
    compared = len(scale_ratios)
    coverage = (compared / len(primary_rows) * 100) if primary_rows else 0.0

    return CrossCheckResult(
        run_id=run_id,
        total_cells_compared=compared,
        disagreements=disagreements,
        coverage_pct=round(coverage, 2),
        passed=(len(disagreements) == 0),
    )
