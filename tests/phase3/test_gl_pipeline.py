"""Phase 3 — GL/TB: three real-world layouts, planted defects, independent truth."""
from collections import defaultdict
from datetime import date
import json
import pytest
import polars as pl

from src.fde.config.coa import load_coa
from src.fde.synthetic.startup_world import generate_world
from src.fde.synthetic.exporters import export_gl
from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.accounting.amounts import parse_amount
from src.fde.accounting.journal_checks import verify_entry_balance
from src.fde.accounting.ledger import rollup, validate_hierarchy
from src.fde.accounting.statements import tie_to_supplied
from src.fde.core.money import MoneyError
from src.fde.core.periods import month_end
from src.fde.pipeline.gate import Gate

COA_CFG = load_coa("config/coa/startup_saas_v1.json")
COA = COA_CFG.to_entries()
WORLD = generate_world(seed=7)
CFG = GLConfig(entity=WORLD.entity, data_provenance="synthetic", coa_version=COA_CFG.version)
CFG_QB = GLConfig(entity=WORLD.entity, data_provenance="synthetic", coa_version=COA_CFG.version, date_order="MDY")  # QuickBooks US
NB = {e.account_code: e.normal_balance for e in COA}
STMT = {e.account_code: e.statement for e in COA}


def truth_pnl(world):
    """Independent aggregation straight from the generator's entries (no engine code)."""
    out = defaultdict(int)
    for e in world.entries:
        p = month_end(e["date"].year, e["date"].month)
        for acct, dr, cr in e["lines"]:
            if STMT[acct] == "income":
                out[(p, acct)] += (dr - cr) if NB[acct] == "debit" else (cr - dr)
    return {k: v for k, v in out.items() if v != 0}


@pytest.mark.parametrize("style", ["quickbooks", "xero", "odoo"])
def test_clean_export_ties_to_independent_truth(tmp_path, style):
    f = tmp_path / f"{style}.xlsx"
    export_gl(WORLD, f, style, COA)
    r = run_gl_pipeline(f, f"gl_{style}", CFG_QB if style == "quickbooks" else CFG, COA, out_dir=tmp_path / "o")
    assert r.gate == Gate.PASS, (r.checks, r.extension.get("statement_issues"))
    assert all(r.checks.values()), r.checks
    assert r.quarantined_entries == 0
    got = {(row["period"], row["account_code"]): row["amount_minor"] for row in r.derived.pnl.iter_rows(named=True)}
    assert got == truth_pnl(WORLD)                                   # exact, every month x account
    # accounting identity and cash flow at every period
    assert r.derived.checks["assets_eq_liabilities_plus_equity"] and r.derived.checks["cash_flow_ties_to_cash_movement"]
    assert all(d["diff"] == 0 for d in r.derived.identity_detail)
    m = json.loads(r.manifest_path.read_text())
    assert m["source_type"] == "tb" and m["grain"] == "journal_line"
    assert m["extensions"]["gl"]["tb_balance_check"]["balanced"] is True


def test_quickbooks_layout_facts_are_counted_not_hidden(tmp_path):
    f = tmp_path / "qb.xlsx"; export_gl(WORLD, f, "quickbooks", COA)
    r = run_gl_pipeline(f, "qb", CFG_QB, COA, out_dir=tmp_path / "o")
    rd = r.extension["reader"]
    assert rd["skipped_total_rows"] == 1 and rd["forward_filled_lines"] > 0 and rd["skipped_blank_rows"] > 0


def test_planted_defects_are_quarantined_by_entry_and_books_stay_balanced(tmp_path):
    f = tmp_path / "bad.xlsx"
    truth = export_gl(WORLD, f, "quickbooks", COA, defects=True)
    r = run_gl_pipeline(f, "bad", CFG_QB, COA, out_dir=tmp_path / "o")
    q = pl.read_parquet(r.manifest_path.parent / "quarantine.parquet")
    q_by = {(row["reason"]): row for row in q.iter_rows(named=True)}
    assert r.quarantined_entries == 3                                  # unbalanced + unresolved account + the lost bad-date entry
    assert "unbalanced_entry" in q_by and "unresolved" in q_by and "bad_date" in q_by
    # the garbage-date line AND its orphaned continuation line are both quarantined, none vanish
    assert q.filter(pl.col("reason") == "bad_date").height == 1
    assert q.filter((pl.col("method") == "reader") & (pl.col("reason") == "data_error")).height == 1
    assert truth["bad_date_rows"] == 2
    # the books that were posted still balance and the identity still holds
    assert r.checks["tb_debits_equal_credits"] and r.checks["assets_eq_liabilities_plus_equity"]
    # the duplicate import is surfaced as a warning, not hidden and not silently dropped
    assert r.checks["no_duplicate_entries"] is False
    assert r.gate == Gate.PASS_WITH_WARNINGS
    assert r.checks["no_silent_drops"] is True


def test_ambiguous_dates_fail_loud_unless_declared(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Journal Entry", "Date", "Account", "Debit", "Credit"])
    ws.append(["J1", "03/04/2025", "1000", 10, None]); ws.append(["J1", "03/04/2025", "3000", None, 10])
    f = tmp_path / "amb.xlsx"; wb.save(f)
    r = run_gl_pipeline(f, "amb", CFG, COA, out_dir=tmp_path / "a")
    assert r.gate == Gate.FAIL and r.journal_df.height == 0           # nothing guessed
    r2 = run_gl_pipeline(f, "amb2", GLConfig(entity="E", data_provenance="synthetic", date_order="DMY"), COA, out_dir=tmp_path / "b")
    assert r2.journal_df["posting_date"][0] == date(2025, 4, 3)


def test_hierarchy_rollup_equals_sum_of_children(tmp_path):
    f = tmp_path / "o.xlsx"; export_gl(WORLD, f, "odoo", COA)
    r = run_gl_pipeline(f, "h", CFG, COA, out_dir=tmp_path / "o")
    assert validate_hierarchy(COA) == []
    rl = rollup(r.tb_df, COA)
    p = WORLD.months[5]
    parent = rl.filter((pl.col("account_code") == "6000") & (pl.col("period") == p))["net_minor"][0]
    kids = r.tb_df.filter(pl.col("account_code").is_in(["6010", "6020", "6030", "6040", "6050", "6060", "6090"]) & (pl.col("period") == p))["net_minor"].sum()
    assert parent == kids


def test_tb_derived_vs_supplied_statement_tie(tmp_path):
    f = tmp_path / "q.xlsx"; export_gl(WORLD, f, "quickbooks", COA)
    supplied = pl.DataFrame([{"entity": WORLD.entity, "period": p, "account_code": a, "amount_minor": v,
                              "measure_type": "flow", "source_row": 1} for (p, a), v in truth_pnl(WORLD).items()],
                            schema={"entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
                                    "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64})
    r = run_gl_pipeline(f, "t1", CFG_QB, COA, out_dir=tmp_path / "a", supplied_ledger=supplied)
    assert r.extension["tie_to_supplied"]["tied"] is True
    tampered = supplied.with_columns(pl.when(pl.int_range(pl.len()) == 5).then(pl.col("amount_minor") + 1).otherwise(pl.col("amount_minor")).alias("amount_minor"))
    r2 = run_gl_pipeline(f, "t2", CFG_QB, COA, out_dir=tmp_path / "b", supplied_ledger=tampered)
    assert r2.extension["tie_to_supplied"]["tied"] is False and r2.gate == Gate.PASS_WITH_WARNINGS


def test_unit_scale_and_currency_minor_units(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["Journal Entry", "Date", "Account", "Debit", "Credit"])
    ws.append(["J1", "2025-01-15", "1000", 2, None]); ws.append(["J1", "2025-01-15", "3000", None, 2])
    f = tmp_path / "m.xlsx"; wb.save(f)
    r = run_gl_pipeline(f, "m", GLConfig(entity="E", data_provenance="synthetic", unit_scale=1_000_000), COA, out_dir=tmp_path / "o")
    assert r.journal_df["debit_minor"].sum() == 200_000_000          # $2m in cents


# ---------- unit ----------
@pytest.mark.parametrize("raw,exp", [("$1,234.50", "1234.50"), ("(500.00)", "-500.00"), ("-", "0"), ("1,000", "1000"), ("12-", "-12"), (None, "0")])
def test_parse_amount(raw, exp):
    from decimal import Decimal
    assert parse_amount(raw) == Decimal(exp)


@pytest.mark.parametrize("raw", ["1.234,50", "12abc", "1,2,3"])
def test_parse_amount_rejects_locale_ambiguity(raw):
    with pytest.raises(MoneyError):
        parse_amount(raw)


def test_verify_entry_balance_unit():
    lines = [{"entry_id": "A", "debit_minor": 5, "credit_minor": 0, "source_row": 1},
             {"entry_id": "A", "debit_minor": 0, "credit_minor": 4, "source_row": 2},
             {"entry_id": "B", "debit_minor": 3, "credit_minor": 0, "source_row": 3},
             {"entry_id": "B", "debit_minor": 0, "credit_minor": 3, "source_row": 4}]
    bad = verify_entry_balance(lines)
    assert [b["entry_id"] for b in bad] == ["A"] and bad[0]["diff_minor"] == 1


def test_ambiguous_quickbooks_dates_are_not_silently_dropped(tmp_path):
    """Regression: with MM/DD dates and no declared order, entries were rejected at read time and vanished
    from the gate arithmetic. They must count as lost entries and FAIL the run — never a quiet PASS."""
    f = tmp_path / "qb.xlsx"; export_gl(WORLD, f, "quickbooks", COA)
    r = run_gl_pipeline(f, "undeclared", CFG, COA, out_dir=tmp_path / "o")      # no date_order
    assert r.extension["lost_entries_at_read"] > 0
    assert r.gate == Gate.FAIL


def test_most_specific_header_alias_wins_not_the_leftmost(tmp_path):
    """Regression from REAL Xero data: 'Reference' (weak, repeats, often blank) sits left of 'Journal ID'.
    The leftmost-match reader used Reference as the entry id and rejected 137 of 465 lines."""
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["General Ledger Detail"]); ws.append([])
    ws.append(["Date", "Account", "Source", "Description", "Reference", "Journal ID", "Debit", "Credit"])
    ws.append([date(2025, 1, 5), "1000", "Spend Money", "x", "Fee", 11, 10, 0]); ws.append([date(2025, 1, 5), "3000", "Spend Money", "x", None, 11, 0, 10])
    ws.append([date(2025, 2, 5), "1000", "Spend Money", "y", "Fee", 12, 5, 0]); ws.append([date(2025, 2, 5), "3000", "Spend Money", "y", None, 12, 0, 5])
    ws.append(["Total", None, None, None, None, None, 15, 15]); ws.append(["Net movement", None, None, None, None, 0, 0, 0])
    f = tmp_path / "x.xlsx"; wb.save(f)
    r = run_gl_pipeline(f, "x", GLConfig(entity="E", data_provenance="synthetic"), COA, out_dir=tmp_path / "o")
    assert r.gate == Gate.PASS and r.journal_df["entry_id"].unique().sort().to_list() == ["11", "12"]
    assert r.extension["reader"]["skipped_total_rows"] == 2 and r.extension["reader"]["rejected_rows"] == 0
