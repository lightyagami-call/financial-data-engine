"""A = L + E invariant tests."""
import polars as pl
import pytest
from datetime import date
from src.fde.guards.invariants import check_ale_invariant, InvariantError


def _ledger(rows):
    """rows = [(account_code, amount_minor)]"""
    return pl.DataFrame({
        "entity": ["E"] * len(rows),
        "period": [date(2024, 12, 31)] * len(rows),
        "account_code": [r[0] for r in rows],
        "amount_minor": [r[1] for r in rows],
        "measure_type": ["balance"] * len(rows),
        "source_row": list(range(1, len(rows) + 1)),
    })


def test_balanced_passes():
    # A=1500, L=500, E=1000 -> L+E=1500 = A
    df = _ledger([("111", 100000), ("112", 50000), ("321", 50000), ("512", 100000)])
    smap = {"111": "asset", "112": "asset", "321": "liability", "512": "equity"}
    check_ale_invariant(df, section_map=smap)  # no raise


def test_unbalanced_fails():
    # A=1500, L=400, E=1000 -> L+E=1400 != 1500
    df = _ledger([("111", 100000), ("112", 50000), ("321", 40000), ("512", 100000)])
    smap = {"111": "asset", "112": "asset", "321": "liability", "512": "equity"}
    with pytest.raises(InvariantError, match="A = L \\+ E FAILED"):
        check_ale_invariant(df, section_map=smap)


def test_missing_section_map_raises():
    df = _ledger([("111", 100000)])
    with pytest.raises(InvariantError, match="section_map required"):
        check_ale_invariant(df)


def test_unknown_code_raises():
    df = _ledger([("111", 100000), ("999", 50000)])
    smap = {"111": "asset"}  # 999 missing
    with pytest.raises(InvariantError, match="unknown section"):
        check_ale_invariant(df, section_map=smap)


def test_empty_ledger_passes():
    df = pl.DataFrame(schema={
        "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
        "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
    })
    check_ale_invariant(df, section_map={"111": "asset"})  # no raise


def test_real_finch_bs_passes():
    """Regression: real Phase 2 data must pass."""
    from pathlib import Path
    if not Path("outputs/finch_000_bs_v1/ledger.parquet").exists():
        pytest.skip("Phase 2 ledger not built")

    df = pl.read_parquet("outputs/finch_000_bs_v1/ledger.parquet")
    bs = pl.read_excel("data/raw/finch/finch_000_bs_long.xlsx")
    smap = {str(r["Account_Code"]): r["Section"] for r in bs.iter_rows(named=True)}

    check_ale_invariant(df, section_map=smap)  # must not raise
