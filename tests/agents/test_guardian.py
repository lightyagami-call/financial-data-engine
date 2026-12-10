"""Guardian smoke tests — 10 cases across P&L, BS, CF."""
import polars as pl
import pytest
from datetime import date
from pathlib import Path

from src.fde.ai.guardian import Guardian, CheckStatus
from src.fde.ai.factsheet import FactSheet


def _make_ledger(rows):
    return pl.DataFrame(rows, schema={
        "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
        "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
    })


def _repeat_10(rows):
    """Pad with 10 copies to pass coverage check."""
    out = []
    for _ in range(10):
        for r in rows:
            out.append({**r, "source_row": len(out) + 1})
    return out


# ---- FactSheet tests ----

def test_factsheet_from_ledger(tmp_path):
    ledger = _make_ledger([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 100_000, "measure_type": "balance", "source_row": 1},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 50_000, "measure_type": "balance", "source_row": 2},
    ])
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    fs = FactSheet.from_ledger(p, "test_run")
    assert fs.entity == "E"
    assert fs.numbers["111"] == 150_000  # summed


def test_factsheet_empty_ledger(tmp_path):
    """Empty ledger raises — architectural: no silent empty facts.

    Previous behavior (returned empty FactSheet with row_count=0) was
    misleading: downstream consumers would treat it as 'valid but zero rows'
    instead of 'invalid input'. Changed in the scope-architectural redo
    (2026-11-10). The fix: refuse at FactSheet boundary, let Guardian handle
    empty files with explicit FAIL verdict (see guardian.py pre-check).
    """
    ledger = _make_ledger([])
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    with pytest.raises(ValueError, match="Empty ledger"):
        FactSheet.from_ledger(p, "test_run")


# ---- Guardian BS tests ----

def test_guardian_bs_pass_ale(tmp_path):
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 100_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "321",
         "amount_minor": 40_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "512",
         "amount_minor": 60_000, "measure_type": "balance", "source_row": 0},
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    smap = {"111": "asset", "321": "liability", "512": "equity"}
    v = Guardian().validate(p, "test", "bs", section_map=smap)

    assert v.verdict == CheckStatus.PASS
    ale = next(c for c in v.checks if c.name == "A=L+E")
    assert ale.status == CheckStatus.PASS


def test_guardian_bs_fail_ale(tmp_path):
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 100_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "321",
         "amount_minor": 30_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "512",
         "amount_minor": 60_000, "measure_type": "balance", "source_row": 0},
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    smap = {"111": "asset", "321": "liability", "512": "equity"}
    v = Guardian().validate(p, "test", "bs", section_map=smap)

    assert v.verdict == CheckStatus.FAIL
    ale = next(c for c in v.checks if c.name == "A=L+E")
    assert ale.status == CheckStatus.FAIL


def test_guardian_bs_without_section_map_warns(tmp_path):
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 100_000, "measure_type": "balance", "source_row": 0},
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    v = Guardian().validate(p, "test", "bs", section_map=None)
    ale = next(c for c in v.checks if c.name == "A=L+E")
    assert ale.status == CheckStatus.WARN


# ---- Guardian CF tests ----

def test_guardian_cf_pass(tmp_path):
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_OP",
         "amount_minor": 100_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_INV",
         "amount_minor": -30_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_FIN",
         "amount_minor": -20_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_NET",
         "amount_minor": 50_000, "measure_type": "flow", "source_row": 0},
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    v = Guardian().validate(p, "test", "cf")
    assert v.verdict == CheckStatus.PASS
    cf = next(c for c in v.checks if c.name == "CF Math")
    assert cf.status == CheckStatus.PASS


def test_guardian_cf_fail_math(tmp_path):
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_OP",
         "amount_minor": 100_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_INV",
         "amount_minor": -30_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_FIN",
         "amount_minor": -20_000, "measure_type": "flow", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "CF_NET",
         "amount_minor": 40_000, "measure_type": "flow", "source_row": 0},  # wrong
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    v = Guardian().validate(p, "test", "cf")
    assert v.verdict == CheckStatus.FAIL


# ---- Generic checks ----

def test_guardian_empty_ledger_fails(tmp_path):
    ledger = _make_ledger([])
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    v = Guardian().validate(p, "test", "pnl")
    assert v.verdict == CheckStatus.FAIL


def test_guardian_low_rows_warns(tmp_path):
    ledger = _make_ledger([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "4000",
         "amount_minor": 100_000, "measure_type": "flow", "source_row": 1},
    ])
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    v = Guardian().validate(p, "test", "pnl")
    assert v.verdict == CheckStatus.WARN
