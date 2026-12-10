"""Control totals tests."""
from pathlib import Path
import polars as pl
import pytest
from datetime import date

from src.fde.validation.control_totals import (
    ControlTotalCheck, ControlTotalsResult,
    check_coca_cola_reconciliation,
)


def test_result_pass_rate():
    r = ControlTotalsResult(file="test", checks=[
        ControlTotalCheck("test", "n", "i1", 100, 100, 0, True),
        ControlTotalCheck("test", "n", "i2", 200, 200, 0, True),
        ControlTotalCheck("test", "n", "i3", 300, 250, 50, False),
    ])
    assert r.passed == 2
    assert r.failed == 1
    assert r.total == 3
    assert abs(r.pass_rate() - 0.6667) < 0.01


def test_coca_cola_reconciliation_pass(tmp_path):
    """Synthetic ledger with correct formulas."""
    ledger = pl.DataFrame({
        "entity": ["E"] * 4,
        "period": [date(2024, 12, 31)] * 4,
        "account_code": ["4000", "5000", "5100", "6200"],
        "amount_minor": [100000, 40000, 60000, 60000],
        "measure_type": ["flow"] * 4,
        "source_row": [1, 2, 3, 4],
    })
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)
    r = check_coca_cola_reconciliation(p)
    # GP: 600 == 1000 - 400 ✓
    # OpInc: 600 == 600 - 0 - 0 (missing components skip)
    assert r.total >= 1
    assert r.passed >= 1


def test_coca_cola_missing_target_skipped(tmp_path):
    """Only components, no target -> skip."""
    ledger = pl.DataFrame({
        "entity": ["E"],
        "period": [date(2024, 12, 31)],
        "account_code": ["4000"],
        "amount_minor": [100000],
        "measure_type": ["flow"],
        "source_row": [1],
    })
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)
    r = check_coca_cola_reconciliation(p)
    assert r.total == 0


def test_result_empty():
    r = ControlTotalsResult(file="empty")
    assert r.pass_rate() == 0.0
    assert r.total == 0


def test_finch_000_skip_without_file(tmp_path):
    from src.fde.validation.control_totals import check_finch_000_total_column
    fake = tmp_path / "fake.xlsx"
    with pytest.raises(Exception):
        check_finch_000_total_column(fake)


def test_finch_125_skip_without_file(tmp_path):
    from src.fde.validation.control_totals import check_finch_125_aggregate
    fake = tmp_path / "fake.xlsx"
    with pytest.raises(Exception):
        check_finch_125_aggregate(fake)
