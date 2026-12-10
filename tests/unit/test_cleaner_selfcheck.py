from dataclasses import dataclass
import polars as pl
import pytest
from src.fde.guards.cleaner_selfcheck import (
    verify_cleaner_output, CleanerSelfCheckError,
)


@dataclass
class FakeFix:
    source_row: int
    source_col: str
    before: str
    after: str
    rule: str
    run_id: str = "test"


def test_clean_numeric_passes():
    df = pl.DataFrame({"Amount": [100.0, -500.0, 1234.56]})
    verify_cleaner_output(df, "Amount", cell_fixes=[])


def test_leftover_string_raises():
    df = pl.DataFrame({"Amount": ["$500", "1000"]})
    with pytest.raises(CleanerSelfCheckError, match="not numeric"):
        verify_cleaner_output(df, "Amount", cell_fixes=[])


def test_missing_column_raises():
    df = pl.DataFrame({"Wrong": [1]})
    with pytest.raises(CleanerSelfCheckError, match="missing"):
        verify_cleaner_output(df, "Amount", cell_fixes=[])


def test_bad_fix_flagged():
    df = pl.DataFrame({"Amount": [100.0]})
    fixes = [FakeFix(1, "Amount", "(abc)", "abc", "paren_negative")]
    issues = verify_cleaner_output(df, "Amount", cell_fixes=fixes)
    assert len(issues) == 1


def test_good_fix_passes():
    df = pl.DataFrame({"Amount": [-500.0]})
    fixes = [FakeFix(1, "Amount", "(500)", "-500.0", "paren_negative")]
    issues = verify_cleaner_output(df, "Amount", cell_fixes=fixes)
    assert issues == []


def test_nan_raises():
    df = pl.DataFrame({"Amount": [float("nan"), 100.0]})
    with pytest.raises(CleanerSelfCheckError, match="NaN"):
        verify_cleaner_output(df, "Amount", cell_fixes=[])
