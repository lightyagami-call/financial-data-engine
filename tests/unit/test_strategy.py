"""6-layer reader strategy tests — confidence-based routing."""

from pathlib import Path
import pytest
from openpyxl import Workbook

from src.fde.pipeline.reader import (
    read_excel, detect_header,
    ReaderStrategy, Confidence, ReaderError,
)


def _make_xlsx(tmp_path, rows, sheet_name="Sheet1", name="test.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    for r in rows:
        ws.append(r)
    p = tmp_path / name
    wb.save(p)
    return p


# ---- Layer 1: explicit ----
def test_layer1_explicit_header_row(tmp_path):
    p = _make_xlsx(tmp_path, [
        ["Random title"],
        ["Another junk row"],
        ["Account", "Amount"],
        ["Sales", 100],
    ])
    strategy = ReaderStrategy(explicit_header_row=2)
    det = detect_header(p, strategy)
    assert det.header_row == 2
    assert det.confidence == Confidence.HIGH
    assert det.reason == "explicit_override"


def test_layer1_explicit_sheet_alone_uses_heuristic(tmp_path):
    """explicit_sheet alone narrows scope, header still heuristic -> MEDIUM."""
    wb = Workbook()
    ws1 = wb.active; ws1.title = "Cover"; ws1.append(["Cover"])
    ws2 = wb.create_sheet("P&L"); ws2.append(["Account", "Amount"]); ws2.append(["Sales", 100])
    p = tmp_path / "multi.xlsx"
    wb.save(p)
    strategy = ReaderStrategy(explicit_sheet="P&L")
    det = detect_header(p, strategy)
    assert det.sheet_name == "P&L"
    assert det.confidence == Confidence.MEDIUM
    assert det.reason == "structural_heuristic"


def test_layer1_explicit_sheet_and_row_high(tmp_path):
    """explicit_sheet + explicit_header_row -> HIGH (true explicit)."""
    wb = Workbook()
    ws1 = wb.active; ws1.title = "Cover"; ws1.append(["Cover"])
    ws2 = wb.create_sheet("P&L"); ws2.append(["Account", "Amount"]); ws2.append(["Sales", 100])
    p = tmp_path / "multi.xlsx"
    wb.save(p)
    strategy = ReaderStrategy(explicit_sheet="P&L", explicit_header_row=0)
    det = detect_header(p, strategy)
    assert det.sheet_name == "P&L"
    assert det.confidence == Confidence.HIGH
    assert det.reason == "explicit_override"


# ---- Layer 2: expected_columns ----
def test_layer2_expected_columns_match(tmp_path):
    p = _make_xlsx(tmp_path, [
        ["Title junk"],
        ["Account", "Amount"],
        ["Sales", 100],
    ])
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    det = detect_header(p, strategy)
    assert det.header_row == 1
    assert det.confidence == Confidence.HIGH
    assert det.reason == "expected_columns_match"


def test_layer2_expected_columns_subset(tmp_path):
    """Expected columns as subset of extra columns."""
    p = _make_xlsx(tmp_path, [
        ["Account", "Description", "Amount", "Currency"],
        ["Sales", "Q1", 100, "INR"],
    ])
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    det = detect_header(p, strategy)
    assert det.header_row == 0
    assert det.confidence == Confidence.HIGH


# ---- Layer 3: multi-sheet ----
def test_layer3_probes_all_sheets(tmp_path):
    """Sheet 0 is cover, Sheet 1 has real data -> picks Sheet 1."""
    wb = Workbook()
    ws1 = wb.active; ws1.title = "Cover"; ws1.append(["Cover page"])
    ws2 = wb.create_sheet("Data")
    ws2.append(["Account", "Amount"])
    ws2.append(["Sales", 1000])
    ws2.append(["COGS", 500])
    p = tmp_path / "multi.xlsx"
    wb.save(p)
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    det = detect_header(p, strategy)
    assert det.sheet_name == "Data"
    assert det.confidence == Confidence.HIGH


def test_layer3_ambiguous_high_downgrades(tmp_path):
    """Two sheets both match expected_columns -> ambiguous -> MEDIUM."""
    wb = Workbook()
    ws1 = wb.active; ws1.title = "S1"
    ws1.append(["Account", "Amount"]); ws1.append(["Sales", 100])
    ws2 = wb.create_sheet("S2")
    ws2.append(["Account", "Amount"]); ws2.append(["COGS", 200])
    p = tmp_path / "ambig.xlsx"
    wb.save(p)
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    det = detect_header(p, strategy)
    assert det.confidence == Confidence.MEDIUM
    assert det.reason == "ambiguous_multiple_high_sheets"


# ---- Layer 4: heuristic ----
def test_layer4_messy_first_rows_strings(tmp_path):
    """Original bug regression: all-string first data rows."""
    p = _make_xlsx(tmp_path, [
        ["Title"],
        ["Account", "Amount"],
        ["Sales", "#REF!"],
        ["Revenu", "12 lakh"],
        ["COGS", 500],
    ])
    det = detect_header(p)  # no hints at all
    assert det.header_row == 1
    assert det.confidence == Confidence.MEDIUM
    assert det.reason == "structural_heuristic"


# ---- Layer 5: headerless ----
def test_layer5_headerless_detected(tmp_path):
    """No header, all data rows numeric-ish."""
    p = _make_xlsx(tmp_path, [
        [1000, 2000, 3000],
        [1500, 2500, 3500],
    ])
    det = detect_header(p)
    assert det.header_row is None
    assert det.confidence == Confidence.LOW
    assert det.reason == "headerless_detected"


def test_layer5_headerless_read_raises_by_default(tmp_path):
    """LOW confidence below MEDIUM gate -> ReaderError."""
    p = _make_xlsx(tmp_path, [
        [1000, 2000],
        [1500, 2500],
    ])
    with pytest.raises(ReaderError, match="Low-confidence"):
        read_excel(p)


# ---- Layer 6: fail loud ----
def test_layer6_fail_loud_empty_sheets(tmp_path):
    """All sheets empty -> ReaderError."""
    wb = Workbook()
    wb.active.title = "Empty"
    p = tmp_path / "empty.xlsx"
    wb.save(p)
    with pytest.raises(ReaderError, match="Header detection failed"):
        detect_header(p)


# ---- Integration ----
def test_reader_returns_confidence_in_meta(tmp_path):
    p = _make_xlsx(tmp_path, [
        ["Account", "Amount"],
        ["Sales", 1000],
    ])
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    df, meta = read_excel(p, strategy=strategy)
    assert meta["confidence"] == "high"
    assert meta["reason"] == "expected_columns_match"
    assert "Account" in df.columns


def test_reader_single_row_file(tmp_path):
    """Header-only file -> still detected (MEDIUM), empty df."""
    p = _make_xlsx(tmp_path, [["Account", "Amount"]])
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    df, meta = read_excel(p, strategy=strategy)
    assert df.height == 0
    assert meta["header_row"] == 0


def test_reader_backward_compat_sheet_zero(tmp_path):
    """Old signature read_excel(path) still works."""
    p = _make_xlsx(tmp_path, [
        ["Account", "Amount"],
        ["Sales", 1000],
    ])
    df, _ = read_excel(p)
    assert df.height == 1
    assert "Account" in df.columns


def test_reader_backward_compat_expected_columns(tmp_path):
    """Old signature read_excel(path, expected_columns=[...]) still works."""
    p = _make_xlsx(tmp_path, [
        ["Title junk"],
        ["Account", "Amount"],
        ["Sales", 1000],
    ])
    df, meta = read_excel(p, expected_columns=["Account", "Amount"])
    assert df.height == 1
    assert meta["header_row"] == 1


def test_reader_ambiguous_candidates_preserved(tmp_path):
    """Candidates audit trail exists in meta."""
    wb = Workbook()
    ws1 = wb.active; ws1.title = "S1"
    ws1.append(["Account", "Amount"]); ws1.append(["Sales", 100])
    ws2 = wb.create_sheet("S2")
    ws2.append(["Account", "Amount"]); ws2.append(["COGS", 200])
    p = tmp_path / "ambig.xlsx"
    wb.save(p)
    strategy = ReaderStrategy(expected_columns=["Account", "Amount"])
    df, meta = read_excel(p, strategy=strategy)
    assert len(meta["candidates"]) == 2
