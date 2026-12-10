"""Process Explainer tests — anti-hallucination focus."""
import json
from pathlib import Path

import pytest

from src.fde.ai.explainer_models import (
    ExplainerFact, ExplainerContext, ExplainerNarrative, ExplainerSection,
)
from src.fde.ai.explainer_context import build_context
from src.fde.ai.process_explainer import ProcessExplainer


# --- Schema anti-hallucination tests ---

def test_narrative_rejects_bare_numbers():
    """LLM cannot write raw numbers — must use placeholders."""
    with pytest.raises(Exception, match="bare numbers"):
        ExplainerNarrative(
            headline_template="Processed 60 rows",  # ← bare number, BAD
            sections=[ExplainerSection(title="Summary", body_template="Done", fact_ids_cited=[])],
            confidence=0.9,
        )


def test_narrative_allows_placeholders():
    """Placeholders pass validation."""
    n = ExplainerNarrative(
        headline_template="Processed {count_detail} rows",
        sections=[ExplainerSection(title="Summary", body_template="{gate_status}", fact_ids_cited=["gate_status"])],
        confidence=0.9,
    )
    assert "{count_detail}" in n.headline_template


def test_narrative_allows_years():
    """Years (2024) and stage numbers are allowed."""
    n = ExplainerNarrative(
        headline_template="FY2024 report",
        sections=[ExplainerSection(title="Stage 1", body_template="Ran {n_stages} stages", fact_ids_cited=["n_stages"])],
        confidence=0.9,
    )
    assert "FY2024" in n.headline_template


def test_fact_id_pattern_enforced():
    """fact_id must be snake_case."""
    with pytest.raises(Exception):
        ExplainerFact(
            fact_id="Invalid-Fact-ID",  # has dashes and caps
            display_value="x",
            source="trace",
            category="text",
        )


# --- Context builder tests ---

def test_context_from_empty_dir(tmp_path):
    """Empty dir still gets n_stages + total_duration (baseline facts)."""
    ctx = build_context("test_run", tmp_path)
    assert ctx.run_id == "test_run"
    assert ctx.stage_names == []
    # Always-present baseline facts (even if no trace)
    assert "n_stages" in ctx.facts
    assert "total_duration_ms" in ctx.facts
    assert ctx.facts["n_stages"].display_value == "0"


def test_context_from_manifest(tmp_path):
    """Context picks up manifest data."""
    (tmp_path / "manifest.json").write_text(json.dumps({
        "run_id": "test_run",
        "gate": "PASS",
        "entity": "ACME",
        "period_range": ["2024-01-01", "2024-12-31"],
        "data_provenance": "real_anonymized",
        "row_counts": {"detail": 60, "quarantined": 0},
    }))
    ctx = build_context("test_run", tmp_path)
    assert ctx.facts["gate_status"].display_value == "PASS"
    assert ctx.facts["count_detail"].display_value == "60"


def test_context_from_trace(tmp_path):
    """Context picks up trace events."""
    (tmp_path / "trace.jsonl").write_text(
        json.dumps({"event": "stage_end", "stage": "read", "elapsed_ms": 15.2, "rows_out": 60}) + "\n" +
        json.dumps({"event": "stage_end", "stage": "clean", "elapsed_ms": 5.1, "rows_out": 60}) + "\n"
    )
    ctx = build_context("test_run", tmp_path)
    assert ctx.stage_names == ["read", "clean"]
    assert ctx.facts["stage_read"].display_value == "15ms"
    assert ctx.facts["n_stages"].display_value == "2"


# --- Explainer with mocked LLM ---

class _MockLLM:
    def __init__(self, response):
        self.response = response

    def chat(self, **kwargs):
        return {"content": self.response, "cost_usd": 0.0001}


def test_explainer_verifies_unknown_placeholder(tmp_path):
    """LLM invents placeholder → verification fails → fallback."""
    # Set up minimal context
    (tmp_path / "manifest.json").write_text(json.dumps({
        "run_id": "r1", "gate": "PASS", "entity": "A", "period_range": ["2024-01-01", "2024-12-31"],
        "data_provenance": "synthetic", "row_counts": {"detail": 5},
    }))

    # LLM response references non-existent {fake_fact}
    fake_response = json.dumps({
        "headline_template": "Run {fake_fact}",
        "sections": [{"title": "X", "body_template": "body", "fact_ids_cited": ["fake_fact"]}],
        "confidence": 0.9,
    })
    explainer = ProcessExplainer(llm=_MockLLM(fake_response))
    result = explainer.explain("r1", tmp_path)

    assert result["fallback"] is True  # verification failed
    assert "Unknown fact_ids" in result["narrative_md"] or result["verified"] is True


def test_explainer_substitutes_valid_placeholders(tmp_path):
    """Valid placeholders → substituted correctly."""
    (tmp_path / "manifest.json").write_text(json.dumps({
        "run_id": "r1", "gate": "PASS", "entity": "ACME", "period_range": ["2024-01-01", "2024-12-31"],
        "data_provenance": "synthetic", "row_counts": {"detail": 5},
    }))

    valid_response = json.dumps({
        "headline_template": "Run {run_id} finished with {gate_status}",
        "sections": [{"title": "Summary", "body_template": "Entity: {entity}", "fact_ids_cited": ["run_id", "gate_status", "entity"]}],
        "confidence": 0.9,
    })
    explainer = ProcessExplainer(llm=_MockLLM(valid_response))
    result = explainer.explain("r1", tmp_path)

    assert result["fallback"] is not True
    assert "PASS" in result["narrative_md"]
    assert "ACME" in result["narrative_md"]


def test_explainer_rejects_uncertainty_words(tmp_path):
    """LLM prose with 'unknown' → rejected, deterministic fallback used."""
    (tmp_path / "manifest.json").write_text(json.dumps({
        "run_id": "r1", "gate": "PASS", "entity": "ACME",
        "period_range": ["2024-01-01", "2024-12-31"],
        "data_provenance": "synthetic", "row_counts": {"detail": 5},
    }))

    # LLM produces "unknown" as prose (not placeholder)
    bad_response = json.dumps({
        "headline_template": "unknown cash flow for {entity}",
        "sections": [{"title": "Summary", "body_template": "entity: {entity}", "fact_ids_cited": ["entity"]}],
        "confidence": 0.9,
    })
    explainer = ProcessExplainer(llm=_MockLLM(bad_response))
    result = explainer.explain("r1", tmp_path)

    assert result["fallback"] is True
    assert "uncertainty" in result["narrative_md"].lower() or "unknown" not in result["narrative_md"].split("\n")[0].lower()


def test_explainer_accepts_clean_prose(tmp_path):
    """LLM without uncertainty words → accepted normally."""
    (tmp_path / "manifest.json").write_text(json.dumps({
        "run_id": "r1", "gate": "PASS", "entity": "ACME",
        "period_range": ["2024-01-01", "2024-12-31"],
        "data_provenance": "synthetic", "row_counts": {"detail": 5},
    }))

    good_response = json.dumps({
        "headline_template": "{entity} report ({gate_status})",
        "sections": [{"title": "Summary", "body_template": "Entity: {entity}", "fact_ids_cited": ["entity", "gate_status"]}],
        "confidence": 0.9,
    })
    explainer = ProcessExplainer(llm=_MockLLM(good_response))
    result = explainer.explain("r1", tmp_path)

    assert result["fallback"] is False
    assert "ACME" in result["narrative_md"]
