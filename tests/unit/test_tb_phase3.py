"""Phase 3 TB tests — generator, reader, balance."""
from datetime import date
from pathlib import Path

import pytest

from src.fde.synthetic.tb_generator import generate_tb, write_tb_xlsx
from src.fde.pipeline.reader.tb_reader import (
    read_tb_xlsx, verify_balance, _parse_date, _parse_amount,
)


# --- Generator tiers ---

def test_generator_clean_balanced():
    tb = generate_tb(42, 20, tier="clean")
    assert tb.expected_total_debits == tb.expected_total_credits
    assert len(tb.entries) == 40


def test_generator_medium_balanced():
    tb = generate_tb(42, 20, tier="medium")
    assert tb.expected_total_debits == tb.expected_total_credits


def test_generator_chaos_balanced():
    tb = generate_tb(42, 20, tier="chaos")
    assert tb.expected_total_debits == tb.expected_total_credits
    # chaos has multi-line entries → more lines than 2 × n_entries
    assert len(tb.entries) > 40


def test_chaos_has_extra_accounts():
    tb = generate_tb(42, 20, tier="chaos")
    unique_accounts = set(e.account_code for e in tb.entries)
    assert len(unique_accounts) > 20  # more than clean's 12


# --- Reader: dates ---

def test_parse_date_iso():
    assert _parse_date("2024-12-31") == date(2024, 12, 31)


def test_parse_date_dd_mm_yyyy():
    assert _parse_date("31/12/2024") == date(2024, 12, 31)


def test_parse_date_dd_dash_mm():
    assert _parse_date("31-12-2024") == date(2024, 12, 31)


def test_parse_date_from_date_obj():
    assert _parse_date(date(2024, 12, 31)) == date(2024, 12, 31)


def test_parse_date_invalid_raises():
    with pytest.raises(ValueError, match="Unparseable"):
        _parse_date("not a date")


# --- Reader: amounts ---

def test_parse_amount_int():
    assert _parse_amount(1000) == 1000


def test_parse_amount_float():
    assert _parse_amount(1000.5) == 1001


def test_parse_amount_string():
    assert _parse_amount("1,234") == 1234


def test_parse_amount_none():
    assert _parse_amount(None) == 0


def test_parse_amount_empty():
    assert _parse_amount("") == 0


# --- Reader: end-to-end ---

def test_reader_clean_tier(tmp_path):
    tb = generate_tb(42, 20, tier="clean")
    p = tmp_path / "tb.xlsx"
    write_tb_xlsx(tb, p)
    lines, quarantined, meta = read_tb_xlsx(p)
    assert len(lines) == 40
    assert len(quarantined) == 0
    assert meta["quarantined"] == 0


def test_reader_chaos_tier_quarantines_nothing_valid(tmp_path):
    """Chaos tier: mixed dates handled, no quarantine for valid data."""
    tb = generate_tb(42, 20, tier="chaos")
    p = tmp_path / "tb.xlsx"
    write_tb_xlsx(tb, p)
    lines, quarantined, meta = read_tb_xlsx(p)
    assert len(lines) == len(tb.entries)
    assert len(quarantined) == 0  # our chaos data is still valid, just mixed formats


def test_reader_preserves_extra_columns(tmp_path):
    tb = generate_tb(42, 10, tier="chaos")
    p = tmp_path / "tb.xlsx"
    write_tb_xlsx(tb, p)
    _, _, meta = read_tb_xlsx(p)
    assert "Department" in meta["extra_columns"]


def test_reader_quarantines_bad_row(tmp_path):
    """Junk row: must quarantine, not crash."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit"])
    ws.append(["E001", "2024-01-01", "1000", 1000, 0])
    ws.append(["E002", "NOT-A-DATE", "1000", 500, 0])   # bad date
    ws.append(["", "2024-01-01", "1000", 500, 0])        # empty entry_id
    ws.append(["E003", "2024-01-01", "1000", 1000, 0])
    p = tmp_path / "bad.xlsx"
    wb.save(p)

    lines, quarantined, meta = read_tb_xlsx(p)
    assert len(lines) == 2         # E001 + E003 valid
    assert len(quarantined) == 2   # bad date + empty entry_id
    assert "Unparseable" in quarantined[0]["detail"] or "date" in quarantined[0]["detail"].lower()


# --- Balance check ---

def test_balance_globally_ok(tmp_path):
    tb = generate_tb(42, 20, tier="clean")
    p = tmp_path / "tb.xlsx"
    write_tb_xlsx(tb, p)
    lines, _, _ = read_tb_xlsx(p)
    b = verify_balance(lines)
    assert b["globally_balanced"] is True
    assert b["imbalance"] == 0
    assert b["all_periods_balanced"] is True


def test_balance_reports_imbalance_amount(tmp_path):
    """Manually create imbalanced TB → imbalance amount reported."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit"])
    ws.append(["E001", "2024-01-01", "1000", 1000, 0])
    ws.append(["E002", "2024-01-01", "2000", 0, 500])  # imbalanced by 500
    p = tmp_path / "imb.xlsx"
    wb.save(p)

    lines, _, _ = read_tb_xlsx(p)
    b = verify_balance(lines)
    assert b["globally_balanced"] is False
    assert b["imbalance"] == 500
    assert b["period_balance"]["2024-01-01"]["imbalance"] == 500


def test_balance_per_period_detects_partial(tmp_path):
    """Globally balanced but per-period imbalanced — must catch."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit"])
    # Jan: debit 1000, credit 500 (imbalanced +500)
    ws.append(["E001", "2024-01-01", "1000", 1000, 0])
    ws.append(["E002", "2024-01-01", "2000", 0, 500])
    # Feb: debit 500, credit 1000 (imbalanced -500)
    ws.append(["E003", "2024-02-01", "1000", 500, 0])
    ws.append(["E004", "2024-02-01", "2000", 0, 1000])
    # Total: debit 1500, credit 1500 -> globally balanced
    p = tmp_path / "partial.xlsx"
    wb.save(p)

    lines, _, _ = read_tb_xlsx(p)
    b = verify_balance(lines)
    assert b["globally_balanced"] is True      # 1500 = 1500
    assert b["all_periods_balanced"] is False  # Jan +500, Feb -500
    # Verify per-period detail
    assert b["period_balance"]["2024-01-01"]["imbalance"] == 500
    assert b["period_balance"]["2024-02-01"]["imbalance"] == -500



def test_reader_quarantines_none_entry_id(tmp_path):
    """None entry_id (empty cell) → quarantine, not 'None' string."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit"])
    ws.append(["E001", "2024-01-01", "1000", 1000, 0])
    ws.append([None, "2024-01-01", "1000", 500, 0])  # None entry_id
    p = tmp_path / "none_id.xlsx"
    wb.save(p)

    lines, quarantined, _ = read_tb_xlsx(p)
    assert len(lines) == 1
    assert len(quarantined) == 1
    assert "Empty Entry_ID" in quarantined[0]["detail"]
