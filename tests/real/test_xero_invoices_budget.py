"""REAL Xero Demo Company invoice + budget reports, reconciled to the GL. Provenance: real_system_demo."""
import copy
import json
from pathlib import Path

import polars as pl
import pytest

from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.billing.xero_reports import read_receivable_detail, read_payable_detail, reconcile_to_gl, open_counts
from src.fde.config.coa import load_coa
from src.fde.planning.pipeline import run_plan_pipeline, PlanConfig
from src.fde.planning.xero_budget import read_budget_variance

D = Path("corpus/real_system_demo/xero_invoices_budget")
REC, PAY, BUD = D / "xero_receivable_invoice_detail.xlsx", D / "xero_payable_invoice_detail.xlsx", D / "xero_budget_variance.xlsx"
GL = Path("corpus/real_system_demo/xero_demo_global_gl_2026_export2_13cols.xlsx")
EXP = json.loads(Path("corpus/real_system_demo/EXPECTED.json").read_text())
pytestmark = pytest.mark.skipif(not all(p.exists() for p in (REC, PAY, BUD, GL)), reason="real Xero files not present")


@pytest.fixture(scope="module")
def reports():
    return read_receivable_detail(REC), read_payable_detail(PAY)


def test_readers_account_for_every_line(reports):
    (rv, m1), (pv, m2) = reports
    assert (m1["documents"], m1["lines"]) == (35, 43) and (m2["documents"], m2["lines"]) == (39, 39)
    assert sum(d["lines"] for d in rv) == m1["lines"] and all(d["header_total_ties"] for d in rv)     # lines sum to each invoice's own total
    assert {d["doc_type"] for d in rv} == {"invoice", "credit_note"} and sum(d["doc_type"] == "credit_note" for d in rv) == 3


def test_all_nine_invoice_report_checks_tie_to_the_gl_exactly(reports):
    (rv, _), (pv, _) = reports
    res = reconcile_to_gl(rv, pv, GL)
    assert len(res) == 9 and all(c["ties"] for c in res), [c for c in res if not c["ties"]]
    by = {c["check"]: c for c in res}
    assert by["receivable invoices (gross) = AR debits"]["gl_minor"] == 3309118        # 33,091.18; drafts (1,100.00) correctly excluded
    assert by["payable invoices (gross) = AP credits"]["gl_minor"] == 2705406          # voided bill (59.54) correctly excluded


def test_open_document_counts_equal_what_xero_displayed(reports):
    (rv, _), (pv, _) = reports
    assert open_counts(rv)["awaiting_payment"] == 9 and open_counts(pv)["awaiting_payment"] == 12      # Xero Home: "9 awaiting payment", "12 awaiting payment"


def test_amounts_awaiting_payment_differ_from_xero_ui_because_partial_payments_are_not_in_these_reports(reports):
    """Pinned honestly: gross of open documents is 9,762.82 / 9,286.76 but Xero shows 9,194.51 / 8,386.76 — the gap
    (568.31 / 900.00) is partial payments / credit allocations, which the Invoice Detail reports do not contain.
    So per-invoice OUTSTANDING is not verifiable from these files (needs Aged Receivables/Payables Detail)."""
    (rv, _), (pv, _) = reports
    assert open_counts(rv)["gross_minor"] - round(EXP["xero_ui"]["invoices_owed_to_you"] * 100) == 56831
    assert open_counts(pv)["gross_minor"] - round(EXP["xero_ui"]["bills_to_pay"] * 100) == 90000


def test_a_one_cent_error_in_a_report_is_caught(reports):
    (rv, _), (pv, _) = reports
    bad = copy.deepcopy(rv); next(d for d in bad if d["doc_type"] == "invoice" and d["status"] == "paid")["gross_minor"] += 1
    res = reconcile_to_gl(bad, pv, GL)
    failed = [c["check"] for c in res if not c["ties"]]
    assert "receivable invoices (gross) = AR debits" in failed and "payable invoices (gross) = AP credits" not in failed


def test_unknown_layout_fails_loudly(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.append(["foo", "bar"]); ws.append([1, 2]); f = tmp_path / "x.xlsx"; wb.save(f)
    with pytest.raises(ValueError, match="not a Xero invoice-detail report"):
        read_receivable_detail(f)


def test_budget_variance_has_no_budget_and_its_actuals_equal_the_gl_pnl(tmp_path):
    b = read_budget_variance(BUD)
    assert b["budget_defined"] is False and len(b["accounts"]) == 17 and "Jan-Nov 2026" in b["periods"]
    c = load_coa("config/coa/xero_demo_global_v1.json"); coa = c.to_entries(); name = {e.account_code: e.account_name for e in coa}
    r = run_gl_pipeline(GL, "b", GLConfig(entity="X", data_provenance="real_system_demo", coa_version=c.version), coa, out_dir=tmp_path)
    got = {name[a]: v for a, v in r.derived.pnl.group_by("account_code").agg(pl.col("amount_minor").sum()).iter_rows()}
    for acct, v in b["accounts"].items():
        assert v["Jan-Nov 2026"]["actual_minor"] == got[acct], acct          # Xero's actuals == engine P&L, 17/17


def test_plan_pipeline_refuses_a_budget_variance_report_with_guidance(tmp_path):
    c = load_coa("config/coa/xero_demo_global_v1.json")
    with pytest.raises(ValueError, match="Budget Variance"):
        run_plan_pipeline(BUD, "x", PlanConfig(entity="X", data_provenance="real_system_demo"), c.to_entries(), out_dir=tmp_path)
