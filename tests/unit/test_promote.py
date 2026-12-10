"""Promote tests — Path 3: fuzzy -> permanent alias."""

from datetime import date
import pytest

from src.fde.pipeline.mapper import COAMapper, COAEntry, promote_fuzzy


@pytest.fixture
def mapper():
    coa = [
        COAEntry("4000", "Revenue", aliases=["Sales"]),
        COAEntry("5000", "Cost of Goods Sold", aliases=["COGS"]),
    ]
    return COAMapper(coa=coa, fuzzy_threshold=0.85)


def test_promote_adds_alias(mapper):
    promote_fuzzy(mapper, "Revenu", "4000", "adesh", date(2026, 11, 1))
    assert "Revenu" in mapper._code_index["4000"].aliases


def test_promote_makes_next_match_exact(mapper):
    # before promote: fuzzy
    r1 = mapper.match("Revenu")
    assert r1.method == "fuzzy"
    assert r1.needs_approval is True

    promote_fuzzy(mapper, "Revenu", "4000", "adesh", date(2026, 11, 1))

    # after promote: alias exact match
    r2 = mapper.match("Revenu")
    assert r2.method == "alias"
    assert r2.needs_approval is False
    assert r2.account_code == "4000"


def test_promote_idempotent(mapper):
    promote_fuzzy(mapper, "Revenu", "4000", "adesh", date(2026, 11, 1))
    promote_fuzzy(mapper, "Revenu", "4000", "adesh", date(2026, 11, 1))
    aliases = mapper._code_index["4000"].aliases
    assert aliases.count("Revenu") == 1


def test_promote_unknown_account_raises(mapper):
    with pytest.raises(ValueError, match="Unknown account_code"):
        promote_fuzzy(mapper, "Revenu", "9999", "adesh", date(2026, 11, 1))


def test_promote_empty_label_raises(mapper):
    with pytest.raises(ValueError, match="empty"):
        promote_fuzzy(mapper, "  ", "4000", "adesh", date(2026, 11, 1))
