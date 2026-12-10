"""The engine's GL-derived statements vs XERO'S OWN reports (Balance Sheet, Profit & Loss, Trial Balance).

Three independent Xero reports; nothing here is computed by this engine on the Xero side. Xero's exports ship formula
cells without cached values (all 'Total' rows read as 0), so line items are summed here, never the Total cells."""
import datetime as dt
from pathlib import Path

import polars as pl
import pytest
from openpyxl import load_workbook

from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.config.coa import load_coa

R = Path("corpus/real_system_demo/xero_reports")
GL = Path("corpus/real_system_demo/xero_demo_global_gl_2026_export2_13cols.xlsx")
BS = R / "xero_balance_sheet_yearly_comparison.xlsx"
PL = R / "xero_profit_and_loss_by_tracking_category.xlsx"
TB = R / "xero_trial_balance_2025-01-01_to_2026-09-30.xlsx"
pytestmark = pytest.mark.skipif(not all(p.exists() for p in (GL, BS, PL, TB)), reason="real Xero report files not present")
isf = lambda v: isinstance(v, str) and v.startswith("=")


def _rows(p, formulas=False):
    return list(load_workbook(p, data_only=not formulas).active.iter_rows(values_only=True))


def mismatches(a: dict, b: dict) -> list:
    return [(k, v, b.get(k)) for k, v in a.items() if b.get(k) is None or round(v, 2) != round(b[k], 2)]


@pytest.fixture(scope="module")
def eng(tmp_path_factory):
    c = load_coa("config/coa/xero_demo_global_v1.json"); coa = c.to_entries()
    r = run_gl_pipeline(GL, "stmt", GLConfig(entity="X", data_provenance="real_system_demo", coa_version=c.version), coa,
                        out_dir=tmp_path_factory.mktemp("o"))
    return r, {e.account_code: e.account_name for e in coa}


def xero_balance_sheet():
    out = {}
    for rv, rf in zip(_rows(BS), _rows(BS, True)):
        if rv[1] and isinstance(rv[2], (int, float)) and not isf(rf[2]) and rv[1] != "Account":
            out[rv[1]] = rv[2]
    return out


def xero_pnl():
    out = {}
    for rv, rf in zip(_rows(PL)[6:], _rows(PL, True)[6:]):
        if rv[0] and isinstance(rv[1], (int, float)) and not isf(rf[1]):
            out[rv[0]] = sum(v or 0 for v in rv[1:6])          # five tracking-category columns
    return out


def xero_tb():
    return {rv[1]: (rv[3] or 0) - (rv[4] or 0) for rv in _rows(TB)[5:] if rv[1]}


def test_balance_sheet_all_9_lines_match_xero(eng):
    r, name = eng; bs = r.derived.balance_sheet
    got = {name.get(a, a): v / 100 for a, v in bs.filter(pl.col("period") == bs["period"].max()).select("account_code", "amount_minor").iter_rows()}
    got["Current Year Earnings"] = got.pop("RE_DERIVED")
    x = xero_balance_sheet()
    assert len(x) == 9 and mismatches(x, got) == []


def test_profit_and_loss_all_17_accounts_match_xero(eng):
    r, name = eng
    got = {name[a]: v / 100 for a, v in r.derived.pnl.group_by("account_code").agg(pl.col("amount_minor").sum()).iter_rows()}
    x = xero_pnl()
    assert len(x) == 17 and mismatches(x, got) == []
    assert round(got["Sales"] - sum(v for k, v in got.items() if k != "Sales"), 2) == 8236.73       # Xero's net profit


def test_trial_balance_to_30_sep_2026_all_22_accounts_match_xero(eng):
    r, name = eng
    t = r.tb_df.filter(pl.col("period") <= dt.date(2026, 9, 30)); got = {}
    for a in t["account_code"].unique().to_list():
        s = t.filter(pl.col("account_code") == a)
        got[name[a]] = (s["net_minor"].sum() if s["statement"][0] == "income" else s.sort("period")["cum_net_minor"][-1]) / 100
    x = xero_tb()
    assert len(x) == 22 and mismatches(x, got) == []
    assert round(sum(v for v in x.values() if v > 0), 2) == round(-sum(v for v in x.values() if v < 0), 2)   # Xero's own TB balances


def test_the_comparison_itself_can_fail():
    x = xero_balance_sheet(); y = dict(x); y["Accounts Receivable"] += 0.01
    assert mismatches(x, y) == [("Accounts Receivable", x["Accounts Receivable"], y["Accounts Receivable"])]
