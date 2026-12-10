"""M4 — Cross-phase ties on the tiny tune sample (clean-layer exactness + engine-posted reconciliation).
Provenance: synthetic, DEVELOPMENT-set scores."""
from pathlib import Path
import pytest
from benchmarks.factory_ties import check_ties

D = Path("corpus/finance_factory_tune_tiny")
pytestmark = pytest.mark.skipif(not (D / "clean_gl_journals.csv").exists(), reason="M4 tiny sample not present")


def test_m4_clean_layer_ties_are_exact():
    clean = check_ties(D, use_posted=False)
    for k in ("pnl_ni_eq_cf_ni", "pnl_depr_eq_cf_depr", "bs_cash_eq_cf_end_cash",
              "tb_closing_eq_bs", "tb_movement_eq_pnl", "budget_actuals_eq_pnl",
              "mrr_minus_cn_eq_pnl_rev", "gl_eq_tb_debit_credit"):
        assert clean[k]["fails"] == 0, f"Clean tie {k} failed: {clean[k]}"


def test_m4_posted_ties_flag_only_quarantined_and_undetectable_gaps():
    posted = check_ties(D, use_posted=True)
    assert posted["bs_cash_eq_cf_end_cash"]["fails"] == 0
    assert posted["pnl_ni_eq_cf_ni"]["exact_matches"] >= 33
    assert posted["tb_closing_eq_bs"]["exact_matches"] >= 205
    assert posted["gl_eq_tb_debit_credit"]["exact_matches"] >= 790
