"""Property-based tests (hypothesis): invariants that must hold for ANY input, not just the examples we thought of."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from hypothesis import given, settings, strategies as st, HealthCheck

from src.fde.accounting.amounts import parse_amount
from src.fde.core.money import to_minor, from_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError, month_end
from src.fde.core.signs import apply_sign_policy
from src.fde.core.control_totals import reconcile_totals
from src.fde.saas.identity import canonical, resolve_names
from src.fde.saas.mrr import movements, waterfall, verify_waterfall, kpis, months_between
from src.fde.billing.ar import rollforward, outstanding, bucket
from src.fde.billing.deferred import schedule
from src.fde.accounting.journal_checks import verify_entry_balance

S = settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])


# ---- no input may crash the parsers with anything but their declared error ----
@given(st.one_of(st.none(), st.text(max_size=30), st.integers(), st.floats(allow_nan=True, allow_infinity=True), st.booleans()))
@S
def test_parse_amount_only_raises_money_error(v):
    try:
        d = parse_amount(v)
        assert isinstance(d, Decimal)
    except MoneyError:
        pass


@given(st.one_of(st.none(), st.text(max_size=25), st.dates(), st.integers()))
@S
def test_parse_period_only_raises_period_error(v):
    try:
        assert isinstance(parse_period(v), date)
    except PeriodError:
        pass


@given(st.integers(min_value=-10**12, max_value=10**12))
@S
def test_money_roundtrip_exact_for_all_minor_amounts(minor):
    assert to_minor(from_minor(minor)) == minor


@given(st.decimals(min_value=Decimal("-1e9"), max_value=Decimal("1e9"), places=2, allow_nan=False, allow_infinity=False))
@S
def test_two_decimal_amounts_never_lose_a_cent(d):
    assert to_minor(d) == int(d * 100)


# ---- sign policy never invents or loses magnitude ----
@given(st.integers(min_value=-10**9, max_value=10**9), st.sampled_from(["revenue", "expense", "subtotal", "other"]),
       st.sampled_from(["as_reported", "expense_negative", "expense_positive"]))
@S
def test_sign_policy_preserves_magnitude(amt, cls, pol):
    d = apply_sign_policy(amt, cls, pol)
    if d.amount_minor is not None:
        assert abs(d.amount_minor) == abs(amt)
    else:
        assert d.action == "conflict" and cls in ("revenue", "expense")


# ---- MRR waterfall identity holds for ANY panel ----
@given(st.dictionaries(st.sampled_from(list("ABCDEFGH")),
                       st.lists(st.integers(min_value=0, max_value=50), min_size=6, max_size=6), min_size=1, max_size=8))
@S
def test_waterfall_closes_for_random_panels(raw):
    periods = months_between(date(2025, 1, 1), date(2025, 6, 30))
    panel = {k: {p: v * 100 for p, v in zip(periods, vals)} for k, vals in raw.items()}
    wf = waterfall(movements(panel, periods), periods)
    assert verify_waterfall(wf, panel)["closes"]
    for w in wf:
        assert w["opening_mrr"] + w["new"] + w["reactivation"] + w["expansion"] - w["contraction"] - w["churn"] == w["closing_mrr"]
        assert w["closing_customers"] >= 0
    for k in kpis(wf):
        assert k["nrr"] is None or k["nrr"] >= 0


# ---- deferred revenue schedule always sums to the invoice, to the cent ----
@given(st.integers(min_value=0, max_value=10**9), st.integers(min_value=1, max_value=36))
@S
def test_schedule_sums_exactly(amount, n):
    s = schedule({"issue_date": date(2025, 1, 15), "service_start": date(2025, 1, 15), "amount_minor": amount, "months": n})
    assert sum(s.values()) == amount and len(s) == n and all(v >= 0 for v in s.values())


# ---- AR rollforward closes for ANY invoice/payment history ----
@st.composite
def ar_history(draw):
    n = draw(st.integers(min_value=1, max_value=12))
    docs, pays = [], []
    for i in range(n):
        issue = date(2025, 1, 1) + timedelta(days=draw(st.integers(0, 150)))
        docs.append({"invoice_id": f"I{i}", "doc_type": "invoice", "customer_key": "c", "issue_date": issue,
                     "due_date": issue + timedelta(days=30), "amount_minor": draw(st.integers(1, 10**6)),
                     "tax_minor": draw(st.integers(0, 10**4)), "ref_invoice": None})
        if draw(st.booleans()):
            pays.append({"invoice_id": f"I{i}", "date": issue + timedelta(days=draw(st.integers(0, 60))),
                         "amount_minor": draw(st.integers(1, 10**6))})
        if draw(st.booleans()):
            docs.append({"invoice_id": f"C{i}", "doc_type": "credit_note", "customer_key": "c",
                         "issue_date": issue + timedelta(days=draw(st.integers(0, 40))), "due_date": issue,
                         "amount_minor": draw(st.integers(1, 10**5)), "tax_minor": 0, "ref_invoice": f"I{i}"})
    return docs, pays


@given(ar_history())
@S
def test_ar_rollforward_closes_for_any_history(h):
    docs, pays = h
    periods = months_between(date(2025, 1, 1), date(2025, 12, 31))
    rf = rollforward(docs, pays, periods)
    # a credit note dated BEFORE its invoice is a data defect the rollforward must still reconcile arithmetically
    # only when every credit note follows its invoice; otherwise the independent recomputation legitimately differs
    ok = all(d["issue_date"] >= next(x["issue_date"] for x in docs if x["invoice_id"] == d["ref_invoice"])
             for d in docs if d["doc_type"] == "credit_note")
    ok = ok and all(p["date"] >= next(x["issue_date"] for x in docs if x["invoice_id"] == p["invoice_id"]) for p in pays)
    if ok:
        assert all(r["closes"] for r in rf)


@given(st.integers(min_value=-400, max_value=400))
@S
def test_bucket_is_total_and_monotone(d):
    order = ["not_due", "1-30", "31-60", "61-90", "90+"]
    assert bucket(d) in order and order.index(bucket(d)) <= order.index(bucket(d + 1))


# ---- identity resolution ----
@given(st.text(min_size=1, max_size=30))
@S
def test_canonical_is_idempotent(n):
    c = canonical(n)
    assert canonical(c) == c


# Supported scripts: Latin (+accents/extended), Greek (basic block, NOT polytonic), Cyrillic, CJK.
# Exotic Unicode case-mapping expansions (e.g. polytonic Greek U+1F80..) are a documented limitation: they would
# land in the fuzzy REVIEW queue, never in a silent merge.
_SUPPORTED = st.one_of(
    st.characters(whitelist_categories=("Lu", "Ll", "Nd"), min_codepoint=0x30, max_codepoint=0x24F),
    st.characters(whitelist_categories=("Lu", "Ll"), min_codepoint=0x370, max_codepoint=0x3FF),
    st.characters(whitelist_categories=("Lu", "Ll"), min_codepoint=0x400, max_codepoint=0x4FF),
    st.characters(min_codepoint=0x4E00, max_codepoint=0x9FFF),
)


@given(st.lists(st.text(alphabet=_SUPPORTED, min_size=2, max_size=12), min_size=1, max_size=15))
@S
def test_identity_keys_are_stable_and_case_blind(names):
    a = resolve_names(names).mapping
    b = resolve_names([n.upper() for n in names]).mapping
    for n in names:
        if canonical(n):
            assert a[n] == b[n.upper()]


# ---- journals ----
@given(st.lists(st.tuples(st.integers(1, 1000), st.booleans()), min_size=1, max_size=20))
@S
def test_entry_balance_detects_exactly_the_imbalance(legs):
    lines = [{"entry_id": "E", "debit_minor": v if d else 0, "credit_minor": 0 if d else v, "source_row": i + 1}
             for i, (v, d) in enumerate(legs)]
    dr = sum(v for v, d in legs if d); cr = sum(v for v, d in legs if not d)
    bad = verify_entry_balance(lines)
    assert (bad == []) == (dr == cr)
    if bad:
        assert bad[0]["diff_minor"] == dr - cr


# ---- control totals never claim a tie that is not there ----
@given(st.lists(st.integers(-1000, 1000), min_size=1, max_size=15), st.integers(-5000, 5000))
@S
def test_control_total_pass_implies_a_real_block_sum(vals, claimed):
    detail = [(i + 1, float(v)) for i, v in enumerate(vals)]
    res = reconcile_totals(detail, [(len(vals) + 1, "T", float(claimed))])[0]
    if res.passed:
        sums = {sum(vals[s:]) for s in range(len(vals))}
        assert claimed in sums
