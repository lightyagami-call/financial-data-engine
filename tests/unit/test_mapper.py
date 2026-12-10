"""COA mapper tests — doc §4.5, risk #5, #6."""

from datetime import date
import pytest

from src.fde.pipeline.mapper import COAMapper, COAEntry, results_to_evidence


@pytest.fixture
def mapper():
    coa = [
        COAEntry("4000", "Revenue", aliases=["Sales", "Turnover"]),
        COAEntry("5000", "Cost of Goods Sold", aliases=["COGS"]),
        COAEntry("6000", "Salaries", aliases=["Salary", "Wages"]),
        COAEntry("1000", "Cash", aliases=[]),
    ]
    return COAMapper(coa=coa, rules=[(r"^revenue.*", "4000")], fuzzy_threshold=0.85)


def test_exact_code_match(mapper):
    r = mapper.match("4000")
    assert r.account_code == "4000"
    assert r.method == "code"
    assert not r.needs_approval


def test_alias_match(mapper):
    r = mapper.match("Sales")
    assert r.account_code == "4000"
    assert r.method == "alias"
    assert not r.needs_approval


def test_alias_case_insensitive(mapper):
    r = mapper.match("cogs")
    assert r.account_code == "5000"
    assert r.method == "alias"


def test_rule_match(mapper):
    r = mapper.match("Revenue - Products")
    assert r.account_code == "4000"
    assert r.method == "rule"


def test_fuzzy_suggests_but_does_not_apply(mapper):
    """Typo 'Revenu' -> fuzzy finds 'Revenue' but NEVER auto-applies."""
    r = mapper.match("Revenu")
    assert r.account_code == "4000"
    assert r.method == "fuzzy"
    assert r.needs_approval is True
    assert r.score is not None and r.score >= 0.85
    assert len(r.candidates) >= 1


def test_fuzzy_below_threshold_unresolved(mapper):
    r = mapper.match("XYZ Random Label")
    assert r.account_code is None
    assert r.method == "unresolved"
    assert not r.needs_approval


def test_empty_label_unresolved(mapper):
    r = mapper.match("")
    assert r.method == "unresolved"
    r2 = mapper.match(None)
    assert r2.method == "unresolved"


def test_match_many_deduplicates_calls(mapper):
    results = mapper.match_many(["Sales", "Sales", "COGS", "xyz"])
    assert len(results) == 4
    assert results[0] is results[1]


def test_evidence_for_alias(mapper):
    r = mapper.match("Sales")
    ev = r.to_evidence()
    assert ev is not None
    assert ev.method == "alias"
    assert ev.account_code == "4000"
    assert ev.reviewer_signoff is False


def test_evidence_for_fuzzy_requires_approval(mapper):
    """
    Fixed: unapproved fuzzy -> None (contract: fuzzy never applies without approval).
    With approval -> fuzzy+approval + signoff + approver + approved_at.
    """
    r = mapper.match("Revenu")
    assert r.needs_approval is True
    assert r.method == "fuzzy"
    assert r.score >= 0.85

    # No approval -> None (not evidence)
    ev_no = r.to_evidence()
    assert ev_no is None

    # With approval -> fuzzy+approval + full proof
    ev_yes = r.to_evidence(approved_by="adesh", approved_at=date(2026, 10, 31))
    assert ev_yes is not None
    assert ev_yes.method == "fuzzy+approval"
    assert ev_yes.approver == "adesh"
    assert ev_yes.approved_at == date(2026, 10, 31)
    assert ev_yes.reviewer_signoff is True


def test_unapproved_fuzzy_suggestion_preserved(mapper):
    """
    Nothing silently lost: unapproved fuzzy -> None evidence, BUT suggestion
    data survives in MatchResult.candidates (pipeline uses it for quarantine).
    """
    r = mapper.match("Revenu")
    assert r.needs_approval is True
    assert len(r.candidates) >= 1
    assert r.candidates[0][0] == "Revenue"
    assert r.candidates[0][1] >= 0.85
    assert r.to_evidence() is None
    # Nothing dropped — candidates remain in result object for audit trail


def test_fuzzy_approval_without_date_rejected_by_contract(mapper):
    """Defense in depth: fuzzy+approval without approved_at must fail at contract level."""
    r = mapper.match("Revenu")
    with pytest.raises(Exception, match="approved_at"):
        r.to_evidence(approved_by="adesh", approved_at=None)


def test_results_to_evidence_skips_unapproved_fuzzy(mapper):
    results = mapper.match_many(["Sales", "Revenu", "COGS"])
    evidence = results_to_evidence(results, approvals={}, approval_date=date(2026, 10, 31))
    labels = [e.source_label for e in evidence]
    assert "Sales" in labels
    assert "COGS" in labels
    assert "Revenu" not in labels


def test_results_to_evidence_includes_approved_fuzzy(mapper):
    results = mapper.match_many(["Revenu"])
    evidence = results_to_evidence(
        results,
        approvals={"Revenu": "adesh"},
        approval_date=date(2026, 10, 31),
    )
    assert len(evidence) == 1
    assert evidence[0].method == "fuzzy+approval"
    assert evidence[0].approver == "adesh"


def test_alias_prefix_handles_truncation(mapper):
    """Cell truncated at 58 chars, alias has full label -> prefix match."""
    # 9400-style test: long alias, longer truncated label
    mapper_9400 = COAMapper(coa=[
        COAEntry("9400", "Net Income Attr", aliases=[
            "NET INCOME ATTRIBUTABLE TO SHAREOWNERS",
        ]),
    ])
    r = mapper_9400.match("NET INCOME ATTRIBUTABLE TO SHAREOWNERS OF THE COCA-COLA COMPANY")
    assert r.account_code == "9400"
    assert r.method == "alias_prefix"
    assert not r.needs_approval


def test_alias_prefix_short_label_uses_fuzzy():
    """Label < 20 chars -> no prefix match, falls through to fuzzy."""
    m = COAMapper(coa=[
        COAEntry("4000", "Revenue", aliases=["Revenue from Operations"]),
    ])
    r = m.match("Revenu")  # 6 chars, below 20-char prefix threshold
    assert r.method == "fuzzy"


def test_alias_prefix_longest_wins():
    """When multiple aliases prefix-match, longest wins."""
    m = COAMapper(coa=[
        COAEntry("1000", "A", aliases=["Revenue from operations segment"]),
        COAEntry("2000", "B", aliases=["Revenue from operations"]),
    ])
    # label starts with both aliases; longest (36) wins -> 1000
    r = m.match("Revenue from operations segment extended")
    assert r.account_code == "1000"


def test_alias_prefix_both_directions():
    """Either side can be truncated."""
    m = COAMapper(coa=[
        COAEntry("4000", "Revenue", aliases=[
            "Revenue from operations and other income",
        ]),
    ])
    # Label is truncated version of alias
    r = m.match("Revenue from operations and other")
    assert r.account_code == "4000"
    assert r.method == "alias_prefix"


def test_numeric_code_strips_dot_zero(mapper):
    """Excel stores 703 as float, reads as '703.0' — should match '703'."""
    mapper_codes = COAMapper(coa=[
        COAEntry("703", "Net tenant rental revenue"),
        COAEntry("706.1", "Capital Grants"),
    ])
    # "703.0" should match "703"
    r = mapper_codes.match("703.0")
    assert r.account_code == "703"
    assert not r.needs_approval

    # "706.1" should stay "706.1" (real decimal)
    r2 = mapper_codes.match("706.1")
    assert r2.account_code == "706.1"


def test_numeric_code_passthrough(mapper):
    """Codes without .0 unchanged."""
    mapper_codes = COAMapper(coa=[COAEntry("1103", "Beginning equity")])
    r = mapper_codes.match("1103")
    assert r.account_code == "1103"
