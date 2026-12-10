"""Phase 5 — budget & variance. Truth: budget = actual x known delta, so every variance has an exact answer."""
from datetime import date
import polars as pl
import pytest

from src.fde.config.coa import load_coa
from src.fde.synthetic.startup_world import generate_world
from src.fde.synthetic.exporters import export_budget, pnl_truth
from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.synthetic.exporters import export_gl
from src.fde.planning.pipeline import run_plan_pipeline, PlanConfig
from src.fde.planning.variance import compute_variance, summarize
from src.fde.pipeline.gate import Gate

CFG = load_coa("config/coa/startup_saas_v1.json"); COA = CFG.to_entries()
W = generate_world(seed=7)


@pytest.fixture(scope="module")
def actuals(tmp_path_factory):
    d = tmp_path_factory.mktemp("gl")
    export_gl(W, d / "o.xlsx", "odoo", COA)
    r = run_gl_pipeline(d / "o.xlsx", "gl", GLConfig(entity=W.entity, data_provenance="synthetic"), COA, out_dir=d / "o")
    return r.derived.pnl                                  # Phase 3 output feeds Phase 5


def _pc(**kw):
    return PlanConfig(entity=W.entity, data_provenance="synthetic", **kw)


def test_variance_matches_independent_truth_for_every_cell(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; t = export_budget(W, f, COA)
    r = run_plan_pipeline(f, "p", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    v = r.variance_df.filter(pl.col("status") == "closed")
    n = 0
    for row in v.iter_rows(named=True):
        plan = t["plan"].get((row["period"], row["account_code"]), 0)
        act = t["actual"].get((row["period"], row["account_code"]), 0)
        assert row["plan_minor"] == plan and row["actual_minor"] == act and row["variance_minor"] == act - plan
        n += 1
    assert n > 100


def test_unbudgeted_and_plan_only_accounts_are_flagged_not_zero_filled(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; export_budget(W, f, COA, omit=("6090",))
    r = run_plan_pipeline(f, "p", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    al = r.extension["alignment"]
    assert al["unbudgeted_accounts"] == ["6090"] and al["plan_only_accounts"] == ["4020"]
    assert r.gate == Gate.PASS_WITH_WARNINGS
    miss = r.variance_df.filter(pl.col("plan_missing"))
    assert miss.height == 12 and miss["account_code"].unique().to_list() == ["6090"]


def test_future_periods_are_plan_only_and_excluded_from_variance(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; export_budget(W, f, COA, future_months=3)
    r = run_plan_pipeline(f, "p", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    fut = r.variance_df.filter(pl.col("status") == "future")
    assert fut["period"].n_unique() == 3 and fut["variance_minor"].null_count() == fut.height
    assert fut["actual_minor"].null_count() == fut.height


def test_favorable_logic_by_account_class(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; export_budget(W, f, COA)
    r = run_plan_pipeline(f, "p", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    for row in r.variance_df.filter((pl.col("status") == "closed") & pl.col("favorable").is_not_null()).iter_rows(named=True):
        if row["account_class"] == "revenue":
            assert row["favorable"] == (row["variance_minor"] >= 0)
        else:
            assert row["favorable"] == (row["variance_minor"] <= 0)


def test_expenses_negative_budget_needs_declared_policy_and_never_corrupts(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; t = export_budget(W, f, COA, expenses_negative=True)
    # undeclared convention: expenses stay negative -> variance would be garbage, so it must be LOUD
    bad = run_plan_pipeline(f, "bad", _pc(), COA, actuals=actuals, out_dir=tmp_path / "b")
    assert bad.checks["sign_consistent_with_actuals"] is False and bad.gate == Gate.PASS_WITH_WARNINGS
    ok = run_plan_pipeline(f, "ok", _pc(sign_policy="expense_negative"), COA, actuals=actuals, out_dir=tmp_path / "o")
    v = ok.variance_df.filter((pl.col("status") == "closed") & (pl.col("account_code") == "6010"))
    for row in v.iter_rows(named=True):
        assert row["plan_minor"] == t["plan"][(row["period"], "6010")] > 0      # normalised to natural-positive
    assert ok.extension["sign_audit"]["flipped"] > 0


def test_sheet_total_rows_reconcile(tmp_path, actuals):
    f = tmp_path / "b.xlsx"; export_budget(W, f, COA)
    r = run_plan_pipeline(f, "p", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    assert r.extension["sheet_total_checks"] > 0 and r.checks["plan_totals_tie"]


def test_long_layout_with_scenario_column(tmp_path, actuals):
    f = tmp_path / "l.xlsx"; export_budget(W, f, COA, layout="long")
    r = run_plan_pipeline(f, "l", _pc(), COA, actuals=actuals, out_dir=tmp_path / "o")
    assert r.extension["layout"] == "long" and r.extension["scenarios"] == ["base"]
    assert r.plan_df.height > 0 and r.checks["no_silent_drops"]


def test_unknown_account_is_quarantined(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.append(["Account", "Jan-25"]); ws.append(["Subscription Revenue", 100]); ws.append(["Mystery Line", 5])
    f = tmp_path / "x.xlsx"; wb.save(f)
    r = run_plan_pipeline(f, "x", _pc(), COA, out_dir=tmp_path / "o")
    assert r.quarantined == 1 and r.plan_df.height == 1 and r.checks["no_silent_drops"]


def test_variance_unit_and_summary():
    classes = {"4010": "revenue", "6010": "expense"}
    plan = [{"scenario": "base", "period": date(2025, 1, 31), "account_code": "4010", "amount_minor": 1000},
            {"scenario": "base", "period": date(2025, 1, 31), "account_code": "6010", "amount_minor": 400}]
    act = [{"period": date(2025, 1, 31), "account_code": "4010", "amount_minor": 1100},
           {"period": date(2025, 1, 31), "account_code": "6010", "amount_minor": 500},
           {"period": date(2025, 1, 31), "account_code": "6090", "amount_minor": 50}]
    rows = compute_variance(plan, act, classes, date(2025, 1, 31), materiality_abs_minor=0)
    by = {r["account_code"]: r for r in rows}
    assert by["4010"]["favorable"] is True and by["6010"]["favorable"] is False and by["6090"]["plan_missing"] is True
    s = summarize(rows)[0]
    assert s["net_income_plan"] == 600 and s["net_income_actual"] == 600 and s["net_income_variance"] == 0
    assert s["revenue_actual"] == 1100 and s["expense_actual"] == 500
