"""COA Draft schema tests — TQ1 compliant (match= on every raises)."""
import pytest
from src.fde.ai.coa_draft_models import (
    COADraft, COADraftEntry, COADraftEvidence,
)


def _valid_evidence():
    return COADraftEvidence(
        claim="Matches existing 'Sales' alias pattern",
        source="existing_coa",
        value="4000",
    )


# --- Positive cases ---

def test_valid_llm_entry():
    e = COADraftEntry(
        source_label="Tata Revenue",
        suggested_code="4000",
        method="llm",
        confidence=0.92,
        evidence=[_valid_evidence()],
    )
    assert e.suggested_code == "4000"
    assert e.confidence == 0.92


def test_valid_exact_entry():
    """Exact match requires confidence >= 0.95."""
    e = COADraftEntry(
        source_label="Revenue",
        suggested_code="4000",
        method="exact",
        confidence=0.98,
        evidence=[_valid_evidence()],
    )
    assert e.method == "exact"


def test_valid_cannot_determine():
    """cannot_determine=True with confidence <= 0.5 is valid."""
    e = COADraftEntry(
        source_label="Random XYZ",
        suggested_code=None,
        method="unresolved",
        confidence=0.2,
        evidence=[COADraftEvidence(
            claim="No fuzzy match above 0.5 threshold",
            source="fuzzy",
            value="best=0.42",
        )],
        cannot_determine=True,
    )
    assert e.cannot_determine is True


# --- Negative cases (TQ1: match= required) ---

def test_rejects_cannot_determine_high_confidence():
    """Model validator: cannot_determine + confidence > 0.5 rejected."""
    with pytest.raises(Exception, match="cannot_determine=True requires confidence"):
        COADraftEntry(
            source_label="Test",
            suggested_code=None,
            method="unresolved",
            confidence=0.9,
            evidence=[_valid_evidence()],
            cannot_determine=True,
        )


def test_rejects_exact_low_confidence():
    """Model validator: exact match requires confidence >= 0.95."""
    with pytest.raises(Exception, match="exact match must have confidence"):
        COADraftEntry(
            source_label="Test",
            suggested_code="4000",
            method="exact",
            confidence=0.7,
            evidence=[_valid_evidence()],
        )


def test_rejects_empty_evidence():
    """Field validator: evidence list cannot be empty."""
    with pytest.raises(Exception, match="at least 1 item"):
        COADraftEntry(
            source_label="Test",
            suggested_code="4000",
            method="llm",
            confidence=0.85,
            evidence=[],
        )


def test_rejects_short_claim():
    """Field validator: evidence claim min_length=5."""
    with pytest.raises(Exception, match="at least 5"):
        COADraftEvidence(claim="test", source="reasoning", value="v")


# --- Draft-level ---

def test_draft_stats():
    entries = [
        COADraftEntry(
            source_label="A", suggested_code="4000", method="llm",
            confidence=0.9, evidence=[_valid_evidence()],
        ),
        COADraftEntry(
            source_label="B", suggested_code=None, method="unresolved",
            confidence=0.2,
            evidence=[COADraftEvidence(claim="no match", source="fuzzy", value="0.3")],
            cannot_determine=True,
        ),
    ]
    d = COADraft(
        source_file="tata.xlsx",
        version="0.1.0-draft",
        status="draft",
        entries=entries,
    )
    s = d.stats
    assert s["total"] == 2
    assert s["resolved"] == 1
    assert s["unresolved"] == 1
    assert 0.5 < s["avg_confidence"] < 0.6


def test_draft_status_literal():
    """Status must be draft/reviewed/approved."""
    with pytest.raises(Exception):
        COADraft(
            source_file="x",
            version="0.1",
            status="garbage",  # invalid
            entries=[],
        )
