"""Guard framework tests — 3-layer defense."""
import polars as pl
import pytest
from src.fde.guards import (
    preflight_check, PreflightError,
    check_mapper_integrity, InvariantError,
    check_reader_invariant, check_output_invariant,
    postflight_check,
)


# --- Preflight ---
def test_preflight_missing_column_raises():
    df = pl.DataFrame({"Wrong": ["a"], "Amount": [1]})
    with pytest.raises(PreflightError, match="Missing columns"):
        preflight_check(df, "Account", "Amount")


def test_preflight_long_label_raises():
    df = pl.DataFrame({"Account": ["a" * 250], "Amount": [1]})
    with pytest.raises(PreflightError, match="Label length"):
        preflight_check(df, "Account", "Amount")


def test_preflight_numeric_dtype_warns():
    df = pl.DataFrame({"Account": [703.0, 706.0], "Amount": [1, 2]})
    report = preflight_check(df, "Account", "Amount")
    assert any("numeric dtype" in w for w in report["warnings"])


def test_preflight_all_numeric_labels_warns():
    df = pl.DataFrame({"Account": ["703", "706", "1000"], "Amount": [1, 2, 3]})
    report = preflight_check(df, "Account", "Amount")
    assert any("numeric" in w.lower() for w in report["warnings"])


# --- Mapper integrity (THE critical one) ---
def test_mapper_integrity_pass():
    check_mapper_integrity(
        iteration_labels=["703", "706", "1000"],
        resolved_keys={"703", "706"},
        label_column="Account",
    )


def test_mapper_integrity_catches_bug8():
    """Resolved '703' but iteration has '703.0' — the Finch bug."""
    with pytest.raises(InvariantError, match="MAPPER KEY MISMATCH"):
        check_mapper_integrity(
            iteration_labels=["703.0", "706.0"],
            resolved_keys={"703", "706"},
            label_column="Account",
        )


def test_mapper_integrity_partial_orphan():
    with pytest.raises(InvariantError):
        check_mapper_integrity(
            iteration_labels=["A", "B", "C"],
            resolved_keys={"A", "B", "X"},  # X is orphan
            label_column="Account",
        )


# --- Reader invariant ---
def test_reader_invariant_pass():
    # 3 data + 1 title + 0 total + 1 blank + 1 header = 6 rows
    meta = {"title_rows": [0], "total_rows": [], "blank_rows": [2],
            "header_row": 1, "raw_row_count": 6}
    check_reader_invariant(meta, df_rows=3)


def test_reader_invariant_catches_drop():
    meta = {"title_rows": [0], "total_rows": [], "blank_rows": [],
            "header_row": 1, "raw_row_count": 10}
    with pytest.raises(InvariantError, match="Reader dropped"):
        check_reader_invariant(meta, df_rows=3)  # 3+1+0+0+1=5 != 10


# --- Output invariant ---
def test_output_invariant_pass():
    check_output_invariant(input_rows=10, ledger_rows=8, quarantine_rows=2)


def test_output_invariant_catches_drop():
    with pytest.raises(InvariantError, match="OUTPUT MISMATCH"):
        check_output_invariant(input_rows=10, ledger_rows=5, quarantine_rows=2)


# --- Postflight ---
def test_postflight_sum_match():
    warnings = postflight_check(
        input_amounts=[100.0, 200.0],
        ledger_amounts=[10000, 20000],  # in paise
        quarantine_amounts=[],
    )
    assert len(warnings) == 0


def test_postflight_sum_mismatch():
    warnings = postflight_check(
        input_amounts=[100.0, 200.0],
        ledger_amounts=[10000],  # only 100, missing 200
        quarantine_amounts=[],
    )
    assert len(warnings) == 1
    assert "SUM MISMATCH" in warnings[0].message
