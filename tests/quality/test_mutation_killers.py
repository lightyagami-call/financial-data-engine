"""Tests added because MUTATION TESTING showed the suite did not pin these behaviours (first run: 59% killed).
Each test names the mutant it exists to kill. Boundaries, defaults, and untested branches — not decoration."""
from datetime import date
from decimal import Decimal
import polars as pl
import pytest

from src.fde.core.money import to_minor, to_decimal, MoneyError, exponent_for
from src.fde.core.periods import parse_period, PeriodError
from src.fde.core.signs import apply_sign_policy, audit_sign_mix, SignAudit
from src.fde.core.control_totals import reconcile_totals
from src.fde.accounting.amounts import parse_amount
from src.fde.accounting.journal_checks import multi_date_entries, fingerprint
from src.fde.accounting.ledger import build_trial_balance, tb_balance_check, validate_hierarchy, rollup
from src.fde.accounting.statements import derive_statements, tie_to_supplied
from src.fde.pipeline.mapper import COAEntry
from src.fde.saas.identity import key_for, resolve_names
from src.fde.saas.mrr import monthly_amount, movements, waterfall, INTERVAL_MONTHS
from src.fde.planning.variance import compute_variance
from src.fde.billing.ar import aging, dso
from src.fde.billing.deferred import schedule, recon_to_gl


# ============================ money ============================
@pytest.mark.parametrize("ccy,exp", [("JPY", 0), ("KRW", 0), ("VND", 0), ("BHD", 3), ("KWD", 3), ("OMR", 3), ("USD", 2), (None, 2)])
def test_currency_exponents_each_pinned(ccy, exp):
    assert exponent_for(ccy) == exp
    assert to_minor(1, currency=ccy) == 10 ** exp


@pytest.mark.parametrize("v", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_floats_rejected_by_to_decimal_and_parse_amount(v):
    with pytest.raises(MoneyError):
        to_decimal(v)
    with pytest.raises(MoneyError):
        parse_amount(v)


# ============================ periods ============================
@pytest.mark.parametrize("raw,exp", [("05 Jan 2025", date(2025, 1, 5)), ("5-Feb-2025", date(2025, 2, 5)), ("Jan 5, 2025", date(2025, 1, 5)),
                                     ("January 5 2025", date(2025, 1, 5)), ("Mar-26", date(2026, 3, 31)), ("February 2025", date(2025, 2, 28)),
                                     ("13/05/2025", date(2025, 5, 13)), ("05/13/2025", date(2025, 5, 13)), ("2025/03/09", date(2025, 3, 9))])
def test_each_period_format_parses(raw, exp):
    assert parse_period(raw) == exp


def test_day_12_is_ambiguous_but_13_is_not():
    with pytest.raises(PeriodError):
        parse_period("12/05/2025")
    assert parse_period("13/05/2025") == date(2025, 5, 13)


# ============================ signs ============================
def test_sign_audit_starts_at_zero():
    assert SignAudit().as_dict() == {"kept": 0, "flipped": 0, "conflicts": 0, "overridden": 0, "mixed_sign_classes": 0}


@pytest.mark.parametrize("cls,pol,amt,action,out", [
    ("expense", "expense_negative", -5, "flipped", 5), ("expense", "expense_negative", 5, "conflict", None),
    ("expense", "expense_negative", -1, "flipped", 1), ("expense", "expense_negative", 1, "conflict", None),
    ("expense", "expense_positive", 5, "kept", 5), ("expense", "expense_positive", -5, "conflict", None),
    ("expense", "expense_positive", 1, "kept", 1), ("expense", "expense_positive", -1, "conflict", None),
    ("revenue", "expense_positive", 5, "kept", 5), ("revenue", "expense_negative", 5, "kept", 5),
    ("revenue", "expense_negative", -5, "conflict", None), ("revenue", "expense_positive", -1, "conflict", None),
    ("revenue", "expense_positive", 1, "kept", 1),
    ("expense", "as_reported", -5, "n/a", -5), ("revenue", "as_reported", -5, "n/a", -5),
    ("other", "expense_negative", 5, "n/a", 5), ("subtotal", "expense_positive", -5, "n/a", -5),
    ("expense", "expense_negative", 0, "n/a", 0), ("revenue", "expense_positive", 0, "n/a", 0),
])
def test_sign_policy_full_matrix(cls, pol, amt, action, out):
    d = apply_sign_policy(amt, cls, pol)
    assert (d.action, d.amount_minor) == (action, out)


def test_audit_sign_mix_ignores_non_strict_classes_and_zero():
    assert audit_sign_mix([("other", 5), ("other", -5)]) == []
    assert audit_sign_mix([("expense", 0), ("expense", 5)]) == []
    assert audit_sign_mix([("expense", 5), ("expense", -5), ("revenue", 5), ("revenue", -5)]) == ["expense", "revenue"]


# ============================ control totals ============================
def test_total_with_no_detail_above_is_not_passed():
    r = reconcile_totals([], [(1, "T", 5.0)])[0]
    assert r.passed is False and r.actual == 0.0
    r2 = reconcile_totals([(5, 1.0)], [(1, "T", 5.0)])[0]          # detail exists but only BELOW the total
    assert r2.passed is False


@pytest.mark.parametrize("claimed,ok", [(30.0, True), (50.0, True), (60.0, True), (10.0, False), (20.0, False), (40.0, False), (90.0, False), (0.0, False)])
def test_total_matches_only_a_contiguous_block_ending_just_above(claimed, ok):
    detail = [(1, 10.0), (2, 20.0), (3, 30.0)]
    r = reconcile_totals(detail, [(4, "T", claimed)])[0]
    assert r.passed is ok                                           # 30=last, 50=last two, 60=all; 10/20/40 are not blocks


def test_block_total_is_found_by_block_not_by_fallback_to_full_sum():
    r = reconcile_totals([(1, 100.0), (2, 20.0), (3, 30.0)], [(4, "Subtotal", 50.0)])[0]
    assert r.passed and r.actual == 50.0


# ============================ amounts ============================
@pytest.mark.parametrize("raw,exp", [("(5)", "-5"), ("(1,234.56)", "-1234.56"), ("-12.50", "-12.50"), ("+5", "5"), ("-7", "-7"), ("(0.5)", "-0.5")])
def test_amount_sign_forms(raw, exp):
    assert parse_amount(raw) == Decimal(exp)


@pytest.mark.parametrize("raw", ["(500", "500)", "((5))", "-"])
def test_unbalanced_parentheses_are_rejected(raw):
    if raw == "-":
        assert parse_amount(raw) == 0
    else:
        with pytest.raises(MoneyError):
            parse_amount(raw)


# ============================ journal checks ============================
def test_multi_date_entries_flags_exactly_the_multi_date_ones():
    L = lambda e, d: {"entry_id": e, "posting_date": d, "account_code": "1", "debit_minor": 1, "credit_minor": 0, "description": ""}
    lines = [L("A", date(2025, 1, 1)), L("A", date(2025, 1, 2)), L("B", date(2025, 1, 1)), L("B", date(2025, 1, 1))]
    assert multi_date_entries(lines) == ["A"]


def test_fingerprint_is_16_hex_and_description_sensitive():
    base = {"posting_date": date(2025, 1, 1), "account_code": "1", "debit_minor": 5, "credit_minor": 0, "description": "x"}
    f = fingerprint([base])
    assert len(f) == 16 and f != fingerprint([{**base, "description": "y"}])


# ============================ ledger: fiscal-year close & carry-forward ============================
def _lines(spec):
    return [{"entity": "E", "entry_id": f"J{i}", "posting_date": d, "account_code": a, "debit_minor": dr, "credit_minor": cr, "source_row": i + 1}
            for i, (d, a, dr, cr) in enumerate(spec)]


def test_pnl_resets_at_fiscal_year_start_but_balance_sheet_carries():
    spec = [(date(2024, 11, 10), "1000", 1000, 0), (date(2024, 11, 10), "4010", 0, 1000),
            (date(2024, 12, 10), "1000", 500, 0), (date(2024, 12, 10), "4010", 0, 500),
            (date(2025, 1, 10), "1000", 200, 0), (date(2025, 1, 10), "4010", 0, 200)]
    tb = build_trial_balance(_lines(spec), {"1000": "balance", "4010": "income"}, fiscal_year_start_month=1)
    g = lambda a, p: tb.filter((pl.col("account_code") == a) & (pl.col("period") == p)).row(0, named=True)
    assert g("4010", date(2024, 12, 31))["closing_net_minor"] == -1500           # YTD through Dec
    jan = g("4010", date(2025, 1, 31))
    assert jan["opening_net_minor"] == 0 and jan["closing_net_minor"] == -200    # RESET at FY start
    assert jan["cum_net_minor"] == -1700                                          # all-time cumulative never resets
    assert g("1000", date(2025, 1, 31))["opening_net_minor"] == 1500 and g("1000", date(2025, 1, 31))["closing_net_minor"] == 1700


def test_non_january_fiscal_year_resets_in_its_own_month():
    spec = [(date(2025, 2, 10), "1000", 100, 0), (date(2025, 2, 10), "4010", 0, 100),
            (date(2025, 3, 10), "1000", 100, 0), (date(2025, 3, 10), "4010", 0, 100),
            (date(2025, 4, 10), "1000", 100, 0), (date(2025, 4, 10), "4010", 0, 100)]
    tb = build_trial_balance(_lines(spec), {"1000": "balance", "4010": "income"}, fiscal_year_start_month=4)
    r = {row["period"]: row for row in tb.filter(pl.col("account_code") == "4010").iter_rows(named=True)}
    assert r[date(2025, 3, 31)]["closing_net_minor"] == -200                      # no reset in March or February
    assert r[date(2025, 4, 30)]["opening_net_minor"] == 0 and r[date(2025, 4, 30)]["closing_net_minor"] == -100


def test_tb_balance_check_requires_both_totals_and_every_period():
    mk = lambda dr, cr, cum: pl.DataFrame({"period": [date(2025, 1, 31)], "debit_minor": [dr], "credit_minor": [cr], "cum_net_minor": [cum]})
    assert tb_balance_check(mk(5, 5, 0))["balanced"] is True
    assert tb_balance_check(mk(5, 5, 7))["balanced"] is False                     # totals equal but the period does not net to zero
    assert tb_balance_check(mk(5, 4, 0))["balanced"] is False                     # period nets to zero but totals differ


def test_hierarchy_validation_orphan_self_and_cycle():
    E = lambda c, p: COAEntry(c, c, [], p)
    assert validate_hierarchy([E("A", None), E("B", "A")]) == []
    assert any("not in CoA" in i for i in validate_hierarchy([E("A", "ZZ")]))
    assert any("own parent" in i for i in validate_hierarchy([E("A", "A")]))
    assert any("cycle" in i for i in validate_hierarchy([E("A", "B"), E("B", "A")]))


def test_rollup_with_a_single_child_and_single_period():
    coa = [COAEntry("P", "P", [], None, "income"), COAEntry("K", "K", [], "P", "income")]
    tb = pl.DataFrame({"entity": ["E"], "period": [date(2025, 1, 31)], "account_code": ["K"], "statement": ["income"],
                       "debit_minor": [5], "credit_minor": [0], "net_minor": [5], "opening_net_minor": [0],
                       "closing_net_minor": [5], "cum_net_minor": [5]})
    r = rollup(tb, coa).filter(pl.col("account_code") == "P")
    assert r.height == 1 and r["net_minor"][0] == 5 and r["is_rollup"][0] is True and r["statement"][0] == "income"


# ============================ statements ============================
def _coa_small():
    return [COAEntry("1000", "Cash", [], None, "balance", "asset", "debit", "cash"),
            COAEntry("2000", "AP", [], None, "balance", "liability", "credit", "operating"),
            COAEntry("2900", "Other liab", [], None, "balance", "liability", "credit", "none"),
            COAEntry("2950", "Unclassified liab", [], None, "balance", "liability", "credit", None),
            COAEntry("4010", "Rev", [], None, "income", "revenue", "credit", None)]


def _tb(rows):
    return pl.DataFrame(rows, schema={"entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8, "statement": pl.Utf8,
                                      "debit_minor": pl.Int64, "credit_minor": pl.Int64, "net_minor": pl.Int64,
                                      "opening_net_minor": pl.Int64, "closing_net_minor": pl.Int64, "cum_net_minor": pl.Int64}, orient="row")


P = date(2025, 1, 31)


def test_single_row_tb_does_not_crash_and_keeps_entity():
    d = derive_statements(_tb([("ACME", P, "1000", "balance", 5, 0, 5, 0, 5, 5)]), _coa_small())
    assert d.balance_sheet["entity"][0] == "ACME"


def test_retained_earnings_line_only_when_there_is_pnl_activity():
    no_pnl = derive_statements(_tb([("E", P, "1000", "balance", 5, 0, 5, 0, 5, 5), ("E", P, "2000", "balance", 0, 5, -5, 0, -5, -5)]), _coa_small())
    assert "RE_DERIVED" not in no_pnl.balance_sheet["account_code"].to_list()
    with_pnl = derive_statements(_tb([("E", P, "1000", "balance", 5, 0, 5, 0, 5, 5), ("E", P, "4010", "income", 0, 5, -5, 0, -5, -5)]), _coa_small())
    re = with_pnl.balance_sheet.filter(pl.col("account_code") == "RE_DERIVED")
    assert re.height == 1 and re["amount_minor"][0] == 5


def test_identity_detail_adds_up_and_equity_includes_derived_earnings():
    d = derive_statements(_tb([("E", P, "1000", "balance", 10, 0, 10, 0, 10, 10), ("E", P, "2000", "balance", 0, 4, -4, 0, -4, -4),
                               ("E", P, "4010", "income", 0, 6, -6, 0, -6, -6)]), _coa_small())
    x = d.identity_detail[0]
    assert x["assets"] == 10 and x["liabilities"] == 4 and x["equity"] == 6 and x["assets"] == x["liabilities"] + x["equity"] and x["diff"] == 0


def test_cash_flow_categories_none_vs_missing_and_one_minor_unit():
    tb = _tb([("E", P, "1000", "balance", 10, 0, 10, 0, 10, 10), ("E", P, "2000", "balance", 0, 1, -1, 0, -1, -1),
              ("E", P, "2900", "balance", 0, 3, -3, 0, -3, -3), ("E", P, "2950", "balance", 0, 2, -2, 0, -2, -2),
              ("E", P, "4010", "income", 0, 4, -4, 0, -4, -4)])
    d = derive_statements(tb, _coa_small())
    cf = {(r["section"], r["account_code"]): r["amount_minor"] for r in d.cash_flow.iter_rows(named=True)}
    assert cf[("operating", "2000")] == 1                       # a 1-minor-unit effect is not dropped
    assert ("operating", "2900") not in cf                      # category 'none' is deliberately excluded
    assert cf[("operating", "2950*")] == 2                      # missing category: shown starred AND flagged
    assert d.checks["cash_flow_fully_classified"] is False and d.issues
    # the 3 minor units moved by the 'none' account are excluded -> CF cannot tie, and the engine SAYS so
    assert d.checks["cash_flow_ties_to_cash_movement"] is False
    assert any("'none'" in i and "2900" in i and "moved 3 minor units" in i for i in d.issues)


def test_tie_to_supplied_sample_is_capped_at_ten():
    mk = lambda v: pl.DataFrame({"period": [date(2025, 1, 31)] * 12, "account_code": [f"A{i}" for i in range(12)], "amount_minor": [v] * 12})
    t = tie_to_supplied(mk(1), mk(2))
    assert t["mismatched"] == 12 and len(t["sample"]) == 10 and t["tied"] is False
    one = tie_to_supplied(mk(1).head(1), mk(2).head(1))["sample"][0]
    assert one == ("2025-01-31", "A0", 1, 2)                      # (period, account, derived, supplied)


# ============================ identity ============================
def test_customer_key_shape_and_stability():
    k = key_for("acme")
    assert k == key_for("acme") and k.startswith("C-") and len(k) == 12 and k[2:] == k[2:].upper()


def test_resolve_names_drops_none_and_blank_and_labels_methods():
    r = resolve_names([None, "", "   ", "Acme Inc"])
    assert list(r.mapping) == ["Acme Inc"] and len(r.unresolved) == 3
    m = resolve_names(["Acme Inc", "Acmee Labs", "Zed LLC"], approved_merges=[("Acme Inc", "Acmee Labs")])
    methods = {x["source_name"]: x["method"] for x in m.rows}
    assert methods["Zed LLC"] == "exact_canonical" and "approved_merge" in methods.values()
    assert m.mapping["Acme Inc"] == m.mapping["Acmee Labs"]


def test_review_queue_has_each_pair_once_with_one_decimal_score():
    r = resolve_names(["Blue River Analytics Inc.", "Blue River Analytic Labs Inc.", "Zenith Corp"])
    assert len(r.review_queue) == 1
    q = r.review_queue[0]
    assert q["score"] == round(q["score"], 1) and 85 <= q["score"] < 100 and {q["a"], q["b"]} == {"blue river analytics", "blue river analytic labs"}


# ============================ mrr ============================
@pytest.mark.parametrize("alias", sorted(INTERVAL_MONTHS))
def test_every_interval_alias_means_what_it_says(alias):
    n = INTERVAL_MONTHS[alias]
    assert monthly_amount(n * 1000, alias) == 1000
    assert n in (1, 3, 6, 12)


def test_contraction_down_to_one_minor_unit_is_still_a_contraction():
    p = [date(2025, 1, 31), date(2025, 2, 28)]
    mv = movements({"X": {p[0]: 100, p[1]: 1}}, p)
    assert [m["movement"] for m in mv] == ["new", "contraction"]
    assert waterfall(mv, p)[1]["contraction"] == 99


# ============================ variance ============================
def test_zero_variance_is_favorable_and_missing_side_is_zero_not_one():
    cl = {"4010": "revenue", "6010": "expense", "6090": "expense"}
    plan = [{"scenario": "b", "period": P, "account_code": "4010", "amount_minor": 100}, {"scenario": "b", "period": P, "account_code": "6010", "amount_minor": 50}]
    act = [{"period": P, "account_code": "4010", "amount_minor": 100}, {"period": P, "account_code": "6010", "amount_minor": 50},
           {"period": P, "account_code": "6090", "amount_minor": 7}]
    by = {r["account_code"]: r for r in compute_variance(plan, act, cl, P, materiality_abs_minor=0)}
    assert by["4010"]["variance_minor"] == 0 and by["4010"]["favorable"] is True
    assert by["6010"]["variance_minor"] == 0 and by["6010"]["favorable"] is True
    assert by["6090"]["plan_minor"] == 0 and by["6090"]["variance_minor"] == 7 and by["6090"]["plan_missing"]


def test_variance_pct_rounded_to_six_places():
    plan = [{"scenario": "b", "period": P, "account_code": "4010", "amount_minor": 3}]
    act = [{"period": P, "account_code": "4010", "amount_minor": 4}]
    r = compute_variance(plan, act, {"4010": "revenue"}, P)[0]
    assert r["variance_pct"] == 0.333333


# ============================ AR ============================
def test_aging_amounts_and_counts_are_exact():
    docs = [{"invoice_id": "A", "doc_type": "invoice", "customer_key": "c", "issue_date": date(2025, 1, 1), "due_date": date(2025, 1, 31), "amount_minor": 1000, "tax_minor": 0},
            {"invoice_id": "B", "doc_type": "invoice", "customer_key": "c", "issue_date": date(2025, 1, 2), "due_date": date(2025, 1, 31), "amount_minor": 500, "tax_minor": 0}]
    r = aging(docs, [], date(2025, 2, 10))
    assert len(r) == 1 and r[0]["amount_minor"] == 1500 and r[0]["count"] == 2 and r[0]["bucket"] == "1-30"


def test_dso_uses_a_trailing_window_of_exactly_three_months():
    rf = [{"period": date(2025, m, 28), "closing_ar": c, "invoiced": i, "credit_notes": 0} for m, c, i in
          [(1, 100, 100), (2, 300, 200), (3, 300, 300), (4, 900, 400)]]
    d = {r["period"].month: r["dso"] for r in dso(rf)}
    assert d[1] == round(100 / 100 * 30, 1) and d[2] == round(300 / 300 * 60, 1)
    assert d[3] == round(300 / 600 * 90, 1)
    assert d[4] == round(900 / 900 * 90, 1)                       # window drops January: (200+300+400), not 4 months
    assert dso([{"period": P, "closing_ar": 5, "invoiced": 0, "credit_notes": 0}])[0]["dso"] is None


# ============================ deferred ============================
def test_schedule_crosses_year_boundary_correctly():
    s = schedule({"issue_date": date(2024, 11, 5), "service_start": date(2024, 11, 5), "amount_minor": 300, "months": 4})
    assert list(s) == [date(2024, 11, 30), date(2024, 12, 31), date(2025, 1, 31), date(2025, 2, 28)]


def test_recon_to_gl_treats_missing_gl_rows_as_zero():
    tb = pl.DataFrame(schema={"period": pl.Date, "account_code": pl.Utf8, "cum_net_minor": pl.Int64, "net_minor": pl.Int64})
    rf = [{"period": P, "closing_ar": 7}]
    rd = [{"period": P, "deferred_closing": 3, "recognized_after_credits": 5}]
    rows = recon_to_gl([P], rf, rd, {P: 2}, tb, {"ar": "1100", "deferred": "2100", "revenue": "4010", "tax": "2200"})
    assert {r["item"]: (r["gl_minor"], r["diff_minor"]) for r in rows} == {"ar": (0, 7), "deferred_revenue": (0, 3), "revenue": (0, 5), "sales_tax": (0, 2)}


# ============================ round 2 (survivors of the second mutation run) ============================
from src.fde.saas.mrr import months_between, kpis


def test_months_between_crosses_year_boundary():
    assert months_between(date(2024, 11, 1), date(2025, 2, 28)) == [date(2024, 11, 30), date(2024, 12, 31), date(2025, 1, 31), date(2025, 2, 28)]


@pytest.mark.parametrize("prev,cur,mv", [(1, 1, "flat"), (1, 2, "expansion"), (1, 0, "churn"), (5, 3, "contraction"), (5, 5, "flat")])
def test_movements_at_one_minor_unit(prev, cur, mv):
    p = [date(2025, 1, 31), date(2025, 2, 28)]
    got = [m for m in movements({"X": {p[0]: prev, p[1]: cur}}, p) if m["period"] == p[1]]
    assert [m["movement"] for m in got] == [mv]


def test_inactive_customers_produce_no_rows_at_all():
    p = [date(2025, m, 28) for m in range(1, 5)]
    assert movements({"X": {p[0]: 0, p[1]: 0}}, p) == []                       # never active: not 'flat'
    mv = movements({"X": {p[1]: 100, p[2]: 0, p[3]: 0}}, p)
    assert [m["movement"] for m in mv] == ["new", "churn"]                     # no flat rows while churned


def test_reactivation_is_recognised_even_for_one_minor_unit():
    p = [date(2025, m, 28) for m in range(1, 4)]
    mv = movements({"X": {p[0]: 1, p[1]: 0, p[2]: 1}}, p)
    assert [m["movement"] for m in mv] == ["new", "churn", "reactivation"]


def test_arr_is_twelve_times_mrr():
    p = [date(2025, 1, 31)]
    k = kpis(waterfall(movements({"X": {p[0]: 700}}, p), p))[0]
    assert k["mrr"] == 700 and k["arr"] == 8400


def test_review_queue_pair_order_is_deterministic():
    q = resolve_names(["Blue River Analytics Inc.", "Blue River Analytic Labs Inc.", "Zenith Corp"]).review_queue
    assert [(x["a"], x["b"]) for x in q] == [("blue river analytic labs", "blue river analytics")]


def test_one_minor_unit_over_budget_expense_is_unfavorable():
    cl = {"6010": "expense"}
    plan = [{"scenario": "b", "period": P, "account_code": "6010", "amount_minor": 100}]
    act = [{"period": P, "account_code": "6010", "amount_minor": 101}]
    r = compute_variance(plan, act, cl, P)[0]
    assert r["variance_minor"] == 1 and r["favorable"] is False


def test_dso_is_rounded_to_one_decimal():
    rf = [{"period": date(2025, 1, 31), "closing_ar": 1, "invoiced": 7, "credit_notes": 0}]
    assert dso(rf)[0]["dso"] == 4.3                                  # 1/7*30 = 4.2857 -> 4.3 (not 4.29)


def test_recon_subledger_tax_defaults_to_zero_when_no_tax_that_period():
    tb = pl.DataFrame(schema={"period": pl.Date, "account_code": pl.Utf8, "cum_net_minor": pl.Int64, "net_minor": pl.Int64})
    rows = recon_to_gl([P], [{"period": P, "closing_ar": 0}], [{"period": P, "deferred_closing": 0, "recognized_after_credits": 0}], {}, tb,
                       {"ar": "1100", "deferred": "2100", "revenue": "4010", "tax": "2200"})
    assert all(r["subledger_minor"] == 0 and r["ties"] for r in rows)


def test_excluded_account_message_lists_at_most_eight_codes():
    coa = [COAEntry("1000", "Cash", [], None, "balance", "asset", "debit", "cash")] + \
          [COAEntry(f"29{i:02d}", f"L{i}", [], None, "balance", "liability", "credit", "none") for i in range(10)]
    rows = [("E", P, "1000", "balance", 10, 0, 10, 0, 10, 10)] + \
           [("E", P, f"29{i:02d}", "balance", 0, 1, -1, 0, -1, -1) for i in range(10)]
    d = derive_statements(_tb(rows), coa)
    msg = next(i for i in d.issues if "'none'" in i)
    assert msg.count("'29") == 8 and "10 account(s)" in msg
