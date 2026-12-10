"""COA Drafter agent tests — deterministic + LLM paths."""
import polars as pl
import pytest
from pathlib import Path

from src.fde.ai.coa_drafter import COADrafter
from src.fde.config import load_coa


@pytest.fixture
def coca_coa():
    return load_coa("config/coa/coca_cola_v1.json")


@pytest.fixture
def finch_coa():
    return load_coa("config/coa/finch_000_bs_v1.json")


def test_deterministic_only(coca_coa):
    """Known labels → 100% match, zero LLM cost."""
    labels = ["Sales", "COGS", "Revenue", "Gross Profit"]
    draft = COADrafter().draft(labels, coca_coa, "test.xlsx")

    assert draft.stats["total"] == 4
    assert draft.stats["resolved"] == 4
    assert draft.stats["unresolved"] == 0
    assert draft.stats["avg_confidence"] == 1.0
    assert draft.status == "draft"


def test_empty_labels(coca_coa):
    draft = COADrafter().draft([], coca_coa, "test.xlsx")
    assert len(draft.entries) == 0
    assert draft.status == "draft"


def test_duplicates_deduped(coca_coa):
    """Duplicate labels should be deduplicated."""
    labels = ["Sales", "Sales", "Revenue", "Revenue"]
    draft = COADrafter().draft(labels, coca_coa, "test.xlsx")
    assert draft.stats["total"] == 2  # only unique


def test_draft_status_is_draft(coca_coa):
    """Draft is never 'approved' — human must review."""
    draft = COADrafter().draft(["Sales"], coca_coa, "test.xlsx")
    assert draft.status == "draft"


def test_draft_version_format(coca_coa):
    draft = COADrafter().draft(["Sales"], coca_coa, "test.xlsx")
    assert draft.version.startswith("0.1.0-draft-")


@pytest.mark.llm
@pytest.mark.skipif(not Path(".env").exists(), reason="No .env")
def test_llm_cross_domain_honest(coca_coa):
    """HUD labels against Coca-Cola COA → mostly cannot_determine."""
    labels = [
        "Net tenant rental revenue",
        "HUD PHA operating grants",
        "Capital Grants",
        "Other government grants",
    ]
    draft = COADrafter().draft(labels, coca_coa, "test.xlsx")

    # At least 2 should be honest "cannot_determine"
    cannot_count = sum(1 for e in draft.entries if e.cannot_determine)
    assert cannot_count >= 2, f"Only {cannot_count}/4 honest. LLM hallucinating."


@pytest.mark.llm
@pytest.mark.skipif(not Path(".env").exists(), reason="No .env")
def test_llm_never_invents_codes(finch_coa):
    """LLM must NEVER suggest a code not in reference COA."""
    labels = ["Some Unknown Label That Doesn't Exist", "Another Random Thing"]
    draft = COADrafter().draft(labels, finch_coa, "test.xlsx")

    valid_codes = {a.code for a in finch_coa.accounts}
    for e in draft.entries:
        if e.suggested_code is not None:
            assert e.suggested_code in valid_codes, \
                f"LLM invented code '{e.suggested_code}' not in COA"
