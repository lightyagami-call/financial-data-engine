"""Triage Agent tests — deterministic + LLM classification."""
import json
from pathlib import Path

import polars as pl
import pytest

from src.fde.ai.triage_agent import TriageAgent
from src.fde.ai.triage_models import TriageEntry, TriageEvidence, TriageReport
from src.fde.config import load_coa


@pytest.fixture
def coca_coa():
    return load_coa("config/coa/coca_cola_v1.json")


def _make_quarantine(rows):
    return pl.DataFrame(rows, schema={
        "run_id": pl.Utf8, "source_row": pl.Int64, "source_label": pl.Utf8,
        "method": pl.Utf8, "top_candidate": pl.Utf8, "top_score": pl.Float64,
        "candidates_json": pl.Utf8, "reason": pl.Utf8,
    })


# --- Schema tests ---

def test_schema_valid():
    e = TriageEntry(
        row_id=1, source_label="Test",
        issue_type="mapping_miss",
        root_cause="Label not in COA",
        evidence=[TriageEvidence(claim="no match found", source="fuzzy", value="0.3")],
        suggested_action="Add as alias to account 4000",
        confidence=0.85,
    )
    assert e.issue_type == "mapping_miss"


def test_unknown_requires_low_confidence():
    with pytest.raises(Exception, match="unknown issue_type requires confidence"):
        TriageEntry(
            row_id=1, source_label="Test",
            issue_type="unknown",
            root_cause="Cannot determine cause",
            evidence=[TriageEvidence(claim="insufficient data", source="quarantine", value="none")],
            suggested_action="Manual review needed",
            confidence=0.9,
            cannot_determine=True,
        )


def test_evidence_mandatory():
    with pytest.raises(Exception, match="at least 1 item"):
        TriageEntry(
            row_id=1, source_label="Test",
            issue_type="mapping_miss",
            root_cause="Label not in COA",
            evidence=[],
            suggested_action="Add alias",
            confidence=0.5,
        )


# --- Deterministic classification ---

def test_classify_data_quality(tmp_path, coca_coa):
    """#REF! → data_quality."""
    q = _make_quarantine([
        {"run_id": "r1", "source_row": 1, "source_label": "#REF!",
         "method": "unresolved", "top_candidate": None, "top_score": None,
         "candidates_json": "[]", "reason": "unresolved"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert len(report.entries) == 1
    assert report.entries[0].issue_type == "data_quality"
    assert report.entries[0].confidence >= 0.9


def test_classify_mapping_miss_high_fuzzy(tmp_path, coca_coa):
    """High fuzzy score → mapping_miss."""
    q = _make_quarantine([
        {"run_id": "r1", "source_row": 1, "source_label": "Revenu",
         "method": "fuzzy", "top_candidate": "4000", "top_score": 0.92,
         "candidates_json": "[]", "reason": "needs_approval"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert report.entries[0].issue_type == "mapping_miss"


def test_classify_mapping_miss_low_fuzzy(tmp_path, coca_coa):
    """Low fuzzy, unresolved → mapping_miss (needs new account)."""
    q = _make_quarantine([
        {"run_id": "r1", "source_row": 1, "source_label": "HUD PHA grants",
         "method": "unresolved", "top_candidate": "4000", "top_score": 0.42,
         "candidates_json": "[]", "reason": "unresolved"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert report.entries[0].issue_type == "mapping_miss"


def test_empty_quarantine(tmp_path, coca_coa):
    q = _make_quarantine([])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert report.total_quarantined == 0
    assert len(report.entries) == 0


def test_stats_computation():
    entries = [
        TriageEntry(row_id=1, source_label="A", issue_type="mapping_miss",
                    root_cause="x" * 20, evidence=[TriageEvidence(claim="test claim", source="fuzzy", value="v")],
                    suggested_action="y" * 20, confidence=0.9),
        TriageEntry(row_id=2, source_label="B", issue_type="data_quality",
                    root_cause="x" * 20, evidence=[TriageEvidence(claim="test claim", source="quarantine", value="v")],
                    suggested_action="y" * 20, confidence=0.8),
    ]
    report = TriageReport(run_id="r1", total_quarantined=2, entries=entries)
    s = report.stats
    assert s["total"] == 2
    assert s["by_type"]["mapping_miss"] == 1
    assert s["by_type"]["data_quality"] == 1


# --- LLM tests (marked) ---

@pytest.mark.llm
def test_llm_ambiguous_classification(tmp_path, coca_coa):
    """Genuinely ambiguous label → LLM classifies with evidence."""
    if not Path(".env").exists():
        pytest.skip("No .env")

    q = _make_quarantine([
        {"run_id": "r1", "source_row": 1,
         "source_label": "Miscellaneous adjustment to consolidated reserve",
         "method": "unresolved", "top_candidate": "7300", "top_score": 0.55,
         "candidates_json": "[]", "reason": "unresolved"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert len(report.entries) == 1
    entry = report.entries[0]
    assert entry.issue_type in ("mapping_miss", "data_quality", "standard_change", "engine_bug", "unknown")
    assert len(entry.evidence) >= 1
    assert entry.requires_human_review is True


# --- Empty label regression tests (found via real data 2026-11-09) ---

def test_empty_label_classified_as_data_quality(tmp_path, coca_coa):
    """Empty source_label (cleaned from #REF!) → data_quality, not crash."""
    q = _make_quarantine([
        {"run_id": "r1", "source_row": 5, "source_label": "",  # empty!
         "method": "unresolved", "top_candidate": None, "top_score": None,
         "candidates_json": "[]", "reason": "unresolved"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert len(report.entries) == 1
    entry = report.entries[0]
    assert entry.issue_type == "data_quality"
    assert entry.source_label == "[EMPTY_AFTER_CLEANING]"
    assert entry.confidence >= 0.9
    assert entry.requires_human_review is True
    # Recovery path must be documented (evidence OR action)
    full_text = (
        " ".join(f"{e.claim} {e.value}" for e in entry.evidence)
        + " " + entry.suggested_action
    ).lower()
    assert "cell_fixes" in full_text, (
        "Recovery path (cell_fixes reference) missing from evidence+action"
    )


def test_whitespace_only_label_also_treated_as_empty(tmp_path, coca_coa):
    """Whitespace-only label ('   ') → same handling as empty."""
    q = _make_quarantine([
        {"run_id": "r1", "source_row": 6, "source_label": "   ",  # whitespace
         "method": "unresolved", "top_candidate": None, "top_score": None,
         "candidates_json": "[]", "reason": "unresolved"},
    ])
    p = tmp_path / "q.parquet"
    q.write_parquet(p)

    report = TriageAgent().triage("r1", p, coca_coa)
    assert report.entries[0].source_label == "[EMPTY_AFTER_CLEANING]"
