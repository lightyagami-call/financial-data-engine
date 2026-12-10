"""Pandera schema + banner tests."""

from datetime import date
import polars as pl
import pytest
from pandera.errors import SchemaError

from src.fde.pipeline.validator.schemas import validate_ledger
from src.fde.report.banner import banner


def _valid_df():
    return pl.DataFrame({
        "entity": ["ACME", "ACME"],
        "period": [date(2024, 1, 31), date(2024, 2, 29)],
        "account_code": ["4000", "5000"],
        "amount_minor": [100000, -50000],
        "measure_type": ["flow", "flow"],
        "source_row": [5, 6],
    })


def test_validate_ledger_passes():
    df = validate_ledger(_valid_df())
    assert df.height == 2


def test_validate_ledger_rejects_bad_measure():
    bad = _valid_df().with_columns(pl.lit("weird").alias("measure_type"))
    with pytest.raises(SchemaError):
        validate_ledger(bad)


def test_validate_ledger_rejects_zero_source_row():
    bad = _valid_df().with_columns(pl.lit(0).alias("source_row"))
    with pytest.raises(SchemaError):
        validate_ledger(bad)


def test_validate_ledger_rejects_extra_column():
    bad = _valid_df().with_columns(pl.lit("x").alias("junk"))
    with pytest.raises(SchemaError):
        validate_ledger(bad)


def test_banner_synthetic():
    b = banner("synthetic")
    assert "SYNTHETIC" in b


def test_banner_real():
    b = banner("real_anonymized")
    assert "REAL ANONYMIZED" in b
