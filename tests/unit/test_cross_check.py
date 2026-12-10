"""Cross-check observer tests."""
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from openpyxl import Workbook

from src.fde.ai.cross_check import cross_check, CrossCheckResult


def _make_xlsx(path, rows):
    """rows = [(label, amount)]"""
    wb = Workbook()
    ws = wb.active
    ws.append(["Label", "Amount"])
    for label, amt in rows:
        ws.append([label, amt])
    wb.save(path)
    return path


def _make_ledger(path, rows):
    """rows = [(source_row, amount_minor)]"""
    df = pl.DataFrame(
        [{"entity": "E", "period": date(2024, 12, 31),
          "account_code": "4000", "amount_minor": amt,
          "measure_type": "flow", "source_row": sr}
         for sr, amt in rows],
        schema={"entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
                "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64},
    )
    df.write_parquet(path)
    return path


def test_cross_check_consistent(tmp_path):
    """Primary = raw (1:1) → zero disagreements."""
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 100), ("B", 200), ("C", 300)])
    # xlsx rows: 1=header, 2=A, 3=B, 4=C
    ledger = _make_ledger(tmp_path / "l.parquet", [(2, 10000), (3, 20000), (4, 30000)])

    result = cross_check(ledger, xlsx, "test")
    assert result.passed is True
    assert result.total_cells_compared == 3
    assert result.disagreement_count == 0


def test_cross_check_scale_factor_consistent(tmp_path):
    """Primary = raw × 1000 × 100 (paisa) → zero disagreements."""
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 1), ("B", 2), ("C", 3)])
    ledger = _make_ledger(tmp_path / "l.parquet", [(2, 100000), (3, 200000), (4, 300000)])
    # 1 → 1000, 2 → 2000, 3 → 3000 → consistent × 100000 (paisa × 1000)

    result = cross_check(ledger, xlsx, "test")
    assert result.passed is True


def test_cross_check_scale_deviation_detected(tmp_path):
    """One row way off scale → disagreement."""
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 100), ("B", 100), ("C", 100)])
    # Expected: all same × factor. Third row ×100 larger
    ledger = _make_ledger(tmp_path / "l.parquet", [(2, 10000), (3, 10000), (4, 1000000)])

    result = cross_check(ledger, xlsx, "test")
    assert result.passed is False
    assert result.disagreement_count == 1
    assert result.disagreements[0].source_row == 4
    assert "scale_deviation" in result.disagreements[0].reason


def test_cross_check_ghost_row_detected(tmp_path):
    """Primary has row not in source → disagreement."""
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 100)])
    # Ledger has source_row=2 (in source) and source_row=99 (not in source)
    ledger = _make_ledger(tmp_path / "l.parquet", [(2, 10000), (99, 50000)])

    result = cross_check(ledger, xlsx, "test")
    assert result.passed is False
    assert result.disagreement_count == 1
    assert result.disagreements[0].source_row == 99
    assert "primary_row_missing" in result.disagreements[0].reason


def test_cross_check_missing_files_graceful(tmp_path):
    """Missing ledger or source → graceful fail, no crash."""
    result = cross_check(tmp_path / "no.parquet", tmp_path / "no.xlsx", "test")
    assert result.passed is False
    assert result.total_cells_compared == 0


def test_cross_check_empty_ledger_ok(tmp_path):
    """Empty ledger → passed (nothing to disagree with)."""
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 100)])
    ledger = _make_ledger(tmp_path / "l.parquet", [])
    result = cross_check(ledger, xlsx, "test")
    assert result.passed is True


def test_summary_format(tmp_path):
    xlsx = _make_xlsx(tmp_path / "s.xlsx", [("A", 100)])
    ledger = _make_ledger(tmp_path / "l.parquet", [(2, 10000)])
    result = cross_check(ledger, xlsx, "test")
    assert "OK" in result.summary()


# Real Apple CF test
def test_cross_check_real_apple_cf():
    """Real Apple CF: primary ledger vs raw source (top 3 cells check)."""
    source = Path("data/raw/open10k/aapl.xlsx")
    ledger = Path("outputs/apple_cf_v1/ledger.parquet")
    if not source.exists() or not ledger.exists():
        pytest.skip("Apple CF files not found")

    result = cross_check(
        ledger_path=ledger,
        source_xlsx=source,
        run_id="apple_cf_v1",
        amount_col_idx=2,  # Apple CF: col 2 is first year data
    )
    # Whatever the result, it must not crash
    assert result.run_id == "apple_cf_v1"
    # Log summary for visibility
    print(f"\n{result.summary()}")
