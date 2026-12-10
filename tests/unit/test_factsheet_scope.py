"""FactSheet scope validator — regression tests."""
import polars as pl
import pytest
from datetime import date
from pathlib import Path

from src.fde.ai.factsheet import FactSheet


def _ledger(periods: list[str]) -> pl.DataFrame:
    rows = []
    for i, p in enumerate(periods):
        rows.append({
            "entity": "E", "period": date.fromisoformat(p),
            "account_code": "CF_OP", "amount_minor": 100 * (i + 1),
            "measure_type": "flow", "source_row": i + 1,
        })
    return pl.DataFrame(rows, schema={
        "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
        "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
    })


def test_aggregate_allows_single_period(tmp_path):
    """Regression: aggregate=True on 1-period ledger is valid (trivial sum)."""
    ledger = _ledger(["2025-09-30"])
    p = tmp_path / "l.parquet"
    ledger.write_parquet(p)

    fs = FactSheet.from_ledger(p, "test", aggregate=True)
    assert fs.scope == "aggregate"
    assert len(fs.periods_included) == 1
    assert fs.numbers["CF_OP"] == 100  # _ledger: 100 * (0+1) = 100


def test_aggregate_requires_at_least_one_period(tmp_path):
    """aggregate with 0 periods → reject."""
    with pytest.raises(Exception, match="at least 1 period"):
        FactSheet(
            run_id="r", entity="E", period="x", scope="aggregate",
            periods_included=[], provenance="synthetic",
            numbers={}, row_count=0,
        )


def test_single_period_requires_exactly_one(tmp_path):
    """single_period + 2 periods → reject (the original bug class)."""
    with pytest.raises(Exception, match="single_period but 2 periods"):
        FactSheet(
            run_id="r", entity="E", period="x", scope="single_period",
            periods_included=["2024-01-01", "2024-12-31"],
            provenance="synthetic", numbers={}, row_count=0,
        )


def test_multi_period_without_scope_raises(tmp_path):
    """10-period ledger, no period= or aggregate= → refuse (prevents silent aggregation)."""
    ledger = _ledger([
        "2016-09-30", "2017-09-30", "2018-09-30", "2019-09-30",
        "2020-09-30", "2021-09-30", "2022-09-30", "2023-09-30",
        "2024-09-30", "2025-09-30",
    ])
    p = tmp_path / "l.parquet"
    ledger.write_parquet(p)

    with pytest.raises(ValueError, match="Must specify period"):
        FactSheet.from_ledger(p, "test")
