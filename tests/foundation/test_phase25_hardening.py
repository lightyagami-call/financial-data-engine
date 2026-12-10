"""Phase 2.5 — regression tests for the 5 review findings (each failed before the fix)."""
from datetime import date
from decimal import Decimal
import json
import pytest
from openpyxl import Workbook

from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError
from src.fde.core.signs import apply_sign_policy, audit_sign_mix
from src.fde.core.control_totals import reconcile_totals
from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.pipeline.mapper import COAEntry
from src.fde.pipeline.gate import Gate

COA = [
    COAEntry("4000", "Revenue", [], account_class="revenue", normal_balance="credit"),
    COAEntry("5000", "Cost of Goods Sold", ["COGS"], account_class="expense", normal_balance="debit"),
    COAEntry("6000", "Salaries", [], account_class="expense", normal_balance="debit"),
]


def _xlsx(tmp_path, rows, header=("Account", "Amount")):
    wb = Workbook(); ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    p = tmp_path / "f.xlsx"; wb.save(p); return p


def _cfg(**kw):
    base = dict(label_column="Account", amount_column="Amount", entity="E",
                period=date(2026, 1, 31), measure_type="flow", data_provenance="synthetic")
    base.update(kw); return PipelineConfig(**base)


# ---------------- money (float -> Decimal) ----------------
def test_money_half_up_no_binary_float_error():
    assert to_minor(1.005) == 101          # old code: int(round(100.49999..)) == 100
    assert to_minor("1,234.50") == 123450
    assert to_minor(5, unit_scale=1_000_000) == 500_000_000
    assert to_minor(1000, currency="JPY") == 1000
    with pytest.raises(MoneyError):
        to_minor("abc")


# ---------------- B2: period fail loud ----------------
def test_period_ambiguous_is_error_unless_declared():
    with pytest.raises(PeriodError):
        parse_period("03/04/2026")
    assert parse_period("03/04/2026", "DMY") == date(2026, 4, 3)
    assert parse_period("03/04/2026", "MDY") == date(2026, 3, 4)
    assert parse_period("25/12/2026") == date(2026, 12, 25)     # unambiguous
    assert parse_period("Jan-26") == date(2026, 1, 31)
    with pytest.raises(PeriodError):
        parse_period("31/02/2026-garbage")


def test_bad_period_row_is_quarantined_not_defaulted(tmp_path):
    p = _xlsx(tmp_path, [("Revenue", 100, "2026-01-31"), ("Revenue", 200, "garbage"), ("Revenue", 300, "2026-03-31")],
              header=("Account", "Amount", "Period"))
    r = run_pipeline(p, "r1", _cfg(period_column="Period"), COA, out_dir=tmp_path / "o")
    assert r.row_counts["detail"] == 2 and r.quarantine_count == 1
    assert sorted(r.ledger_df["amount_minor"].to_list()) == [10000, 30000]   # 200 NOT booked into Jan
    q = json.loads((tmp_path / "o" / "manifest.json").read_text())
    assert q["period_range"] == ["2026-01-31", "2026-03-31"] and q["period_basis"] == "per_row"


# ---------------- B1: sign policy ----------------
def test_sign_policy_unit():
    assert apply_sign_policy(-400000, "expense", "expense_negative").amount_minor == 400000
    assert apply_sign_policy(900000, "expense", "expense_negative").action == "conflict"
    assert apply_sign_policy(900000, "expense", "expense_negative", override="keep").amount_minor == 900000
    assert apply_sign_policy(-5, "revenue", "expense_positive").action == "conflict"
    assert apply_sign_policy(-5, "subtotal", "expense_negative").amount_minor == -5
    assert audit_sign_mix([("expense", -1), ("expense", 2), ("revenue", 3)]) == ["expense"]


def test_mixed_signs_are_surfaced_not_silent(tmp_path):
    """The exact probe: COGS in parentheses, Salaries plain, same column. Old engine: PASS, mixed signs."""
    rows = [("Revenue", 14000), ("Cost of Goods Sold", "(4,000)"), ("Salaries", 9000)]
    p = _xlsx(tmp_path, rows)
    r = run_pipeline(p, "legacy", _cfg(), COA, out_dir=tmp_path / "a")
    assert r.gate == Gate.PASS_WITH_WARNINGS                      # warned, not PASS
    m = json.loads((tmp_path / "a" / "manifest.json").read_text())
    assert m["checks_passed"]["sign_consistent"] is False

    r2 = run_pipeline(p, "strict", _cfg(sign_policy="expense_negative"), COA, out_dir=tmp_path / "b")
    assert r2.quarantine_count == 1                               # Salaries +9000 disagrees -> human decides
    assert sorted(r2.ledger_df["amount_minor"].to_list()) == [400000, 1400000]  # COGS flipped to +

    r3 = run_pipeline(p, "approved", _cfg(sign_policy="expense_negative", sign_overrides={"Salaries": "keep"}),
                      COA, out_dir=tmp_path / "c")
    assert r3.quarantine_count == 0
    assert sorted(r3.ledger_df["amount_minor"].to_list()) == [400000, 900000, 1400000]


# ---------------- B3: manifest tells the truth ----------------
def test_manifest_source_type_and_unit_scale(tmp_path):
    p = _xlsx(tmp_path, [("Revenue", 5)])
    r = run_pipeline(p, "cf", _cfg(source_type="cf", unit_scale=1_000_000), COA, out_dir=tmp_path / "o")
    m = json.loads((tmp_path / "o" / "manifest.json").read_text())
    assert m["source_type"] == "cf" and m["unit_scale"] == 1_000_000
    assert r.ledger_df["amount_minor"].to_list() == [500_000_000]
    r2 = run_pipeline(p, "bs", _cfg(measure_type="balance"), COA, out_dir=tmp_path / "o2")
    assert json.loads((tmp_path / "o2" / "manifest.json").read_text())["source_type"] == "bs"


def test_control_totals_are_computed_from_sheet_total_rows(tmp_path):
    ok = _xlsx(tmp_path, [("Revenue", 100), ("Revenue", 50), ("Total Revenue", 150)])
    r = run_pipeline(ok, "ct_ok", _cfg(), COA, out_dir=tmp_path / "ok")
    m = json.loads((tmp_path / "ok" / "manifest.json").read_text())
    assert len(m["control_totals"]) == 1 and m["control_totals"][0]["passed"] is True
    assert r.gate == Gate.PASS and m["checks_passed"]["control_totals_tie"] is True

    bad = tmp_path / "bad"; bad.mkdir()
    badp = _xlsx(bad, [("Revenue", 100), ("Revenue", 50), ("Total Revenue", 999)])
    r2 = run_pipeline(badp, "ct_bad", _cfg(), COA, out_dir=tmp_path / "badout")
    m2 = json.loads((tmp_path / "badout" / "manifest.json").read_text())
    assert m2["control_totals"][0]["passed"] is False
    assert r2.gate == Gate.PASS_WITH_WARNINGS                    # a lying total is never silent


def test_no_silent_drops_is_computed(tmp_path):
    p = _xlsx(tmp_path, [("Revenue", 1), ("Mystery label", 2)])
    r = run_pipeline(p, "nd", _cfg(), COA, out_dir=tmp_path / "o")
    m = json.loads((tmp_path / "o" / "manifest.json").read_text())
    assert m["checks_passed"]["no_silent_drops"] is True
    assert r.row_counts["detail"] + r.row_counts["quarantined"] == 2


def test_reconcile_totals_nested_subtotals():
    detail = [(1, 10.0), (2, 20.0), (4, 5.0)]
    totals = [(3, "Subtotal A", 30.0), (5, "Grand total", 35.0)]
    res = reconcile_totals(detail, totals)
    assert [c.passed for c in res] == [True, True]


def test_derived_and_repeated_total_labels_are_not_assessed_so_no_false_warning(tmp_path):
    """Regression found by re-running the REAL Finch P&L: stacked multi-program sheets and derived lines ('700', 'Gross profit')
    are not block sums; a mismatch there is not an error and must not downgrade the gate."""
    p = _xlsx(tmp_path, [("Revenue", 100), ("Revenue", 50), ("Gross Profit", 999), ("700", 12345),
                         ("Total Revenue", 150), ("Total Revenue", 31337)])
    r = run_pipeline(p, "d", _cfg(), COA, out_dir=tmp_path / "o")
    m = json.loads((tmp_path / "o" / "manifest.json").read_text())
    assert m["control_totals"] == [] and m["extensions"]["control_totals"]["skipped_not_assessable"] == 2   # the two repeated "Total Revenue" rows
    assert m["checks_passed"]["control_totals_tie"] is True


# ---------------- ingestion generalisation (found by the finance-factory bundle) ----------------
def test_semicolon_csv_underscore_headers_and_minor_unit_suffix_are_read(tmp_path):
    from src.fde.accounting.gl_reader import read_gl
    f = tmp_path / "gl.csv"
    f.write_text("journal_id;posting_date;account_code;debit_usd_minor;credit_usd_minor\n"
                 "J1;2024-01-05;1000;12345;0\nJ1;2024-01-05;4000;0;12345\n")
    rd = read_gl(f, entity="E")
    assert rd.rejected == [] and [(l["debit_minor"], l["credit_minor"]) for l in rd.lines] == [(12345, 0), (0, 12345)]
    assert rd.meta["columns"]["entry_id"] == 0


def test_major_unit_value_in_a_minor_column_is_rejected_not_guessed(tmp_path):
    from src.fde.accounting.gl_reader import read_gl
    f = tmp_path / "gl.csv"
    f.write_text("journal_id,posting_date,account_code,debit_usd_minor,credit_usd_minor\n"
                 "J1,2024-01-05,1000,$123.45,0\nJ1,2024-01-05,4000,0,12345\nJ2,2024-01-06,1000,\"1,234\",0\n")
    rd = read_gl(f, entity="E")
    assert [r["reason"] for r in rd.rejected] == ["data_error"] and "unit ambiguous" in rd.rejected[0]["detail"]
    assert any(l["debit_minor"] == 1234 for l in rd.lines)                       # thousands comma in a minor column is fine


def test_delimiter_and_header_helpers():
    from src.fde.core.headers import sniff_delimiter, norm_header, strip_unit, is_minor_header
    assert sniff_delimiter("a;b;c") == ";" and sniff_delimiter("a,b,c") == "," and sniff_delimiter("a\tb\tc") == "\t" and sniff_delimiter("abc") == ","
    assert norm_header("Customer_ID ") == "customer id" and strip_unit("debit usd minor") == "debit" and is_minor_header("amount_usd_minor")
    assert not is_minor_header("minority_share")
