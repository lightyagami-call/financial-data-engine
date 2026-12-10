"""REAL system export (Xero Demo Company, Global) — the first non-synthetic Phase-3 evidence.

Expected values are NOT produced by this engine: the bank / AR / AP figures are what Xero's own Home screen showed.
Provenance: real_system_demo (genuine Xero layout, fictional demo content)."""
import json
from pathlib import Path

import polars as pl
import pytest
from openpyxl import Workbook

from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.accounting.gl_reader import read_gl
from src.fde.config.coa import load_coa
from src.fde.pipeline.gate import Gate

FILE = Path("corpus/real_system_demo/xero_demo_global_gl_2026.xlsx")
EXP = json.loads(Path("corpus/real_system_demo/EXPECTED.json").read_text())
pytestmark = pytest.mark.skipif(not FILE.exists(), reason="real corpus file not present")


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    c = load_coa("config/coa/xero_demo_global_v1.json")
    cfg = GLConfig(entity="XERO_DEMO_GLOBAL", data_provenance="real_system_demo", coa_version=c.version)
    return run_gl_pipeline(FILE, "xero_real", cfg, c.to_entries(), out_dir=tmp_path_factory.mktemp("o"))


def test_every_line_is_kept_nothing_quarantined(run):
    assert run.journal_df.height == EXP["file"]["data_lines"] and run.quarantined_lines == 0 and run.quarantined_entries == 0
    assert run.extension["reader"]["skipped_total_rows"] == EXP["file"]["footer_rows"]
    assert run.checks["no_silent_drops"]


def test_books_balance_and_identity_holds(run):
    assert run.checks["tb_debits_equal_credits"] and run.checks["assets_eq_liabilities_plus_equity"]
    assert run.checks["cash_flow_ties_to_cash_movement"] and run.checks["cash_flow_fully_classified"]
    assert run.extension["tb_balance_check"]["debits"] == round(EXP["file"]["total_debit"] * 100)


def test_engine_matches_numbers_xero_itself_displayed(run):
    last = run.tb_df["period"].max()
    cum = lambda a: run.tb_df.filter((pl.col("account_code") == a) & (pl.col("period") == last))["cum_net_minor"][0] / 100
    assert cum("1000") == EXP["xero_ui"]["business_bank_balance"]
    assert cum("1100") == EXP["xero_ui"]["invoices_owed_to_you"]
    assert -cum("2000") == EXP["xero_ui"]["bills_to_pay"]


def test_a_genuine_possible_double_entry_is_flagged_not_hidden(run):
    assert run.checks["no_duplicate_entries"] is False and run.gate == Gate.PASS_WITH_WARNINGS
    assert run.extension["duplicate_entry_groups"] == 1


def test_wrong_chart_of_accounts_fails_loudly_instead_of_producing_garbage(tmp_path):
    c = load_coa("config/coa/startup_saas_v1.json")
    r = run_gl_pipeline(FILE, "wrong_coa", GLConfig(entity="X", data_provenance="real_system_demo"), c.to_entries(), out_dir=tmp_path)
    assert r.gate == Gate.FAIL and r.quarantined_entries > 100 and r.journal_df.height < 50


def test_fuzzy_never_auto_maps_sales_to_sales_tax():
    """Real labels exposed the danger: 'Sales' fuzzy-matches 'Sales Tax Payable' at 0.90. It must need approval."""
    from src.fde.pipeline.mapper import COAMapper
    m = COAMapper(coa=load_coa("config/coa/startup_saas_v1.json").to_entries(), fuzzy_threshold=0.85)
    r = m.match("Sales")
    assert r.method == "fuzzy" and r.account_code == "2200" and r.needs_approval is True   # suggestion only, never applied


def test_journal_id_beats_a_blank_reference_column(tmp_path):
    """Regression found on this real file: 'Reference' (often blank) was picked as the entry id over 'Journal ID'."""
    wb = Workbook(); ws = wb.active
    ws.append(["Date", "Account", "Source", "Description", "Reference", "Journal ID", "Debit", "Credit"])
    ws.append(["2026-01-05", "Cash", "Spend", "x", None, 7, 0, 10]); ws.append(["2026-01-05", "Rent", "Spend", "x", None, 7, 10, 0])
    ws.append(["2026-01-06", "Cash", "Spend", "y", "Fee", 8, 0, 5]); ws.append(["2026-01-06", "Fees", "Spend", "y", "Fee", 8, 5, 0])
    f = tmp_path / "x.xlsx"; wb.save(f)
    rd = read_gl(f, entity="E")
    assert rd.rejected == [] and {l["entry_id"] for l in rd.lines} == {"7", "8"} and rd.meta["columns"]["entry_id"] == 5


def test_net_movement_footer_is_a_total_not_a_bad_date(tmp_path):
    wb = Workbook(); ws = wb.active
    ws.append(["Date", "Account", "Journal ID", "Debit", "Credit"])
    ws.append(["2026-01-05", "Cash", 1, 10, 0]); ws.append(["2026-01-05", "Rent", 1, 0, 10])
    ws.append(["Total", None, None, 10, 10]); ws.append(["Net movement", None, 0, 0, 0])
    f = tmp_path / "x.xlsx"; wb.save(f)
    rd = read_gl(f, entity="E")
    assert rd.rejected == [] and rd.meta["skipped_total_rows"] == 2


FILE2 = Path("corpus/real_system_demo/xero_demo_global_gl_2026_export2_13cols.xlsx")


@pytest.mark.skipif(not FILE2.exists(), reason="second export not present")
def test_two_different_exports_of_the_same_ledger_give_identical_books(tmp_path):
    """Same Xero ledger exported twice with different column sets (11 vs 13: +Invoice Number, +Gross)."""
    c = load_coa("config/coa/xero_demo_global_v1.json")
    cfg = GLConfig(entity="X", data_provenance="real_system_demo", coa_version=c.version)
    a = run_gl_pipeline(FILE, "e1", cfg, c.to_entries(), out_dir=tmp_path / "a")
    b = run_gl_pipeline(FILE2, "e2", cfg, c.to_entries(), out_dir=tmp_path / "b")
    key = ["period", "account_code", "net_minor", "cum_net_minor"]
    assert a.tb_df.select(key).sort(key).equals(b.tb_df.select(key).sort(key))
    assert sorted(a.journal_df["entry_id"].unique().to_list()) == sorted(b.journal_df["entry_id"].unique().to_list())
    assert b.journal_df.height == 465 and b.gate == Gate.PASS_WITH_WARNINGS


@pytest.mark.skipif(not FILE2.exists(), reason="second export not present")
def test_invoice_level_open_items_cannot_be_rebuilt_from_the_gl_but_totals_tie():
    """Documented real finding: totals tie to Xero's UI, but item counts do NOT (payment rows lack the invoice number).
    Phase 6 therefore needs a real invoice export; this test pins the finding so nobody 'derives' invoices from the GL."""
    import datetime as dt
    from collections import defaultdict
    from openpyxl import load_workbook
    ws = load_workbook(FILE2, data_only=True).active
    rows = [r for r in ws.iter_rows(min_row=6, values_only=True) if isinstance(r[0], dt.datetime)]
    g = defaultdict(float)
    for r in rows:
        if r[1] == "Accounts Receivable":
            g[(str(r[4]), str(r[3] or "").replace("Payment: ", "").strip())] += (r[7] or 0) - (r[8] or 0)
    open_items = {k: v for k, v in g.items() if abs(v) > 0.005}
    assert round(sum(open_items.values()), 2) == EXP["xero_ui"]["invoices_owed_to_you"]      # total ties
    assert len(open_items) != 9                                                                # Xero shows 9: count does not
