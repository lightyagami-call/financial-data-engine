"""XLSX reader tests — doc §3."""

from pathlib import Path
import pytest
from openpyxl import Workbook

from src.fde.pipeline.reader import read_excel


@pytest.fixture
def simple_xlsx(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws.append(["P&L FY2024", None, None])          # title
    ws.append(["Account", "Amount", "Period"])     # header
    ws.append(["Revenue", 1000, "2024-01-31"])     # data
    ws.append(["Costs", -500, "2024-01-31"])       # data
    p = tmp_path / "simple.xlsx"
    wb.save(p)
    return p


def test_read_excel_basic(simple_xlsx):
    df, meta = read_excel(simple_xlsx)
    assert df.height == 2
    assert "Account" in df.columns
    assert meta["header_row"] == 1
    assert meta["title_rows"] == [0]


def test_read_excel_detects_currency(simple_xlsx):
    _, meta = read_excel(simple_xlsx)
    assert meta["currency"] is None  # no currency symbol in title


def test_read_excel_merged_cells(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Company: ACME", None, None])
    ws.merge_cells("A1:C1")
    ws.append(["Account", "Amount"])
    ws.append(["Revenue", 1000])
    ws.append(["Costs", 500])
    p = tmp_path / "merged.xlsx"
    wb.save(p)
    df, meta = read_excel(p)
    assert df.height == 2
    assert len(meta["merged_ranges"]) == 1


def test_read_excel_total_row_detected(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Account", "Amount"])
    ws.append(["Revenue", 1000])
    ws.append(["Costs", 500])
    ws.append(["Total", 1500])  # total row
    p = tmp_path / "with_total.xlsx"
    wb.save(p)
    df, meta = read_excel(p)
    assert df.height == 2  # total excluded
    assert len(meta["total_rows"]) == 1


def test_read_excel_blank_row_recorded(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Account", "Amount"])
    ws.append(["Revenue", 1000])
    ws.append([None, None])       # blank
    ws.append(["Costs", 500])
    p = tmp_path / "with_blank.xlsx"
    wb.save(p)
    df, meta = read_excel(p)
    assert df.height == 2
    assert len(meta["blank_rows"]) == 1


def test_read_excel_currency_in_title(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["P&L in INR (₹)", None])
    ws.append(["Account", "Amount"])
    ws.append(["Revenue", 1000])
    p = tmp_path / "inr.xlsx"
    wb.save(p)
    _, meta = read_excel(p)
    assert meta["currency"] == "INR"


def test_read_excel_units_in_title(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["All amounts in thousands", None])
    ws.append(["Account", "Amount"])
    ws.append(["Revenue", 1000])
    p = tmp_path / "thousands.xlsx"
    wb.save(p)
    _, meta = read_excel(p)
    assert meta["units"] == "thousand"


def test_read_excel_duplicate_columns(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Amount", "Amount"])  # duplicates
    ws.append([100, 200])
    p = tmp_path / "dupes.xlsx"
    wb.save(p)
    df, _ = read_excel(p)
    assert "Amount" in df.columns
    assert "Amount_1" in df.columns
