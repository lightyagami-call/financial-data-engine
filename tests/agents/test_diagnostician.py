"""Diagnostician smoke tests — uses real LLM (costs ~$0.0003/test)."""
from datetime import date
from pathlib import Path

import polars as pl
import pytest

from src.fde.ai.diagnosis_models import Diagnosis, Evidence
from src.fde.ai.guardian import Guardian, CheckStatus
from src.fde.ai.diagnostician import Diagnostician


def _make_ledger(rows):
    return pl.DataFrame(rows, schema={
        "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
        "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
    })


def _repeat_10(rows):
    out = []
    for _ in range(10):
        for r in rows:
            out.append({**r, "source_row": len(out) + 1})
    return out


# --- Schema tests (no LLM) ---

def test_diagnosis_schema_valid():
    d = Diagnosis(
        failure="A=L+E failed",
        root_cause="Missing equity line",
        evidence=[Evidence(claim="A=100, L+E=90", source="factsheet", value="diff=10")],
        suggested_fix="Add missing equity account",
        confidence=0.85,
    )
    assert d.confidence == 0.85


def test_diagnosis_requires_evidence():
    with pytest.raises(Exception, match="evidence"):
        Diagnosis(
            failure="valid failure description",
            root_cause="x" * 20,
            evidence=[],
            suggested_fix="y" * 20,
            confidence=0.5,
        )


def test_cannot_determine_requires_low_confidence():
    """Model validator fires when field validators pass but confidence contradicts."""
    with pytest.raises(Exception, match="cannot_determine=True requires confidence"):
        Diagnosis(
            failure="valid failure description",
            root_cause="x" * 20,
            evidence=[Evidence(claim="something here", source="factsheet", value="v")],
            suggested_fix="y" * 20,
            confidence=0.9,
            cannot_determine=True,
        )


def test_short_failure_field_rejected_first():
    """Field validators run BEFORE model validators — documents Pydantic v2 order."""
    with pytest.raises(Exception, match="at least 5"):
        Diagnosis(
            failure="test",
            root_cause="x" * 20,
            evidence=[Evidence(claim="something", source="factsheet", value="v")],
            suggested_fix="y" * 20,
            confidence=0.5,
        )


def test_valid_input_passes_all_validators():
    """Positive case — all validators pass cleanly."""
    d = Diagnosis(
        failure="valid failure description",
        root_cause="x" * 20,
        evidence=[Evidence(claim="something here", source="factsheet", value="v")],
        suggested_fix="y" * 20,
        confidence=0.4,
        cannot_determine=True,
    )
    assert d.cannot_determine is True
    assert d.confidence == 0.4


# --- Integration test (real LLM) ---

@pytest.mark.llm
@pytest.mark.skipif(
    not Path(".env").exists(),
    reason="No .env, skipping real LLM test",
)
def test_diagnostician_real_failure(tmp_path):
    """Real LLM diagnoses a known failure."""
    rows = _repeat_10([
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "111",
         "amount_minor": 100_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "321",
         "amount_minor": 30_000, "measure_type": "balance", "source_row": 0},
        {"entity": "E", "period": date(2024, 12, 31), "account_code": "512",
         "amount_minor": 60_000, "measure_type": "balance", "source_row": 0},
    ])
    ledger = _make_ledger(rows)
    p = tmp_path / "ledger.parquet"
    ledger.write_parquet(p)

    smap = {"111": "asset", "321": "liability", "512": "equity"}
    verdict = Guardian().validate(p, "test", "bs", section_map=smap)
    assert verdict.verdict == CheckStatus.FAIL

    diag = Diagnostician()
    result = diag.diagnose(verdict)

    assert result.diagnosis is not None
    assert result.llm_cost_usd > 0
    assert result.llm_cost_usd < 0.01
    print(f"\nDiagnosis: {result.diagnosis.root_cause}")
    print(f"Confidence: {result.diagnosis.confidence}")
    print(f"Cost: ${result.llm_cost_usd:.6f}")


def test_safe_mode_redacts_entity(tmp_path):
    """Safe mode: entity redacted before LLM, audit logged."""
    if not Path(".env").exists():
        pytest.skip("No .env")

    from datetime import date
    import polars as pl
    from src.fde.ai.guardian import Guardian, CheckStatus
    from src.fde.ai.diagnostician import Diagnostician

    rows = [
        {"entity": "SECRET_CLIENT_NAME", "period": date(2024, 12, 31),
         "account_code": "111", "amount_minor": 100000, "measure_type": "balance", "source_row": 1},
        {"entity": "SECRET_CLIENT_NAME", "period": date(2024, 12, 31),
         "account_code": "321", "amount_minor": 30000, "measure_type": "balance", "source_row": 2},
        {"entity": "SECRET_CLIENT_NAME", "period": date(2024, 12, 31),
         "account_code": "512", "amount_minor": 60000, "measure_type": "balance", "source_row": 3},
        {"entity": "SECRET_CLIENT_NAME", "period": date(2024, 12, 31),
         "account_code": "111", "amount_minor": 100000, "measure_type": "balance", "source_row": 4},
        {"entity": "SECRET_CLIENT_NAME", "period": date(2024, 12, 31),
         "account_code": "111", "amount_minor": 100000, "measure_type": "balance", "source_row": 5},
    ]
    df = pl.DataFrame(rows)
    p = tmp_path / "ledger.parquet"
    df.write_parquet(p)

    smap = {"111": "asset", "321": "liability", "512": "equity"}
    verdict = Guardian().validate(p, "secret_run", "bs", section_map=smap)
    assert verdict.verdict == CheckStatus.FAIL

    diag = Diagnostician(safe_mode=True)
    result = diag.diagnose(verdict)

    # Audit log created
    audit_path = Path("outputs/_audit/llm_calls.jsonl")
    assert audit_path.exists()
    audit_text = audit_path.read_text()
    # No PII in audit
    assert "SECRET_CLIENT_NAME" not in audit_text
    assert "secret_run" not in audit_text


def test_safe_mode_actually_redacts(tmp_path):
    """Verify redaction ACTUALLY happened (entities_redacted > 0 in audit)."""
    if not Path(".env").exists():
        pytest.skip("No .env")

    import json
    from datetime import date
    import polars as pl
    from src.fde.ai.guardian import Guardian, CheckStatus
    from src.fde.ai.diagnostician import Diagnostician

    # Clean audit log from previous runs
    audit_path = Path("outputs/_audit/llm_calls.jsonl")
    if audit_path.exists():
        audit_path.unlink()

    rows = [
        {"entity": "SECRET_CORP", "period": date(2024, 12, 31),
         "account_code": "111", "amount_minor": 100000, "measure_type": "balance", "source_row": i + 1}
        for i in range(5)
    ]
    rows.append({"entity": "SECRET_CORP", "period": date(2024, 12, 31),
                 "account_code": "321", "amount_minor": 30000, "measure_type": "balance", "source_row": 6})

    df = pl.DataFrame(rows)
    p = tmp_path / "ledger.parquet"
    df.write_parquet(p)

    smap = {"111": "asset", "321": "liability"}
    verdict = Guardian().validate(p, "secret_run_id", "bs", section_map=smap)
    assert verdict.verdict == CheckStatus.FAIL

    diag = Diagnostician(safe_mode=True)
    result = diag.diagnose(verdict)

    # Audit must exist
    assert audit_path.exists()
    entries = [json.loads(line) for line in audit_path.read_text().splitlines() if line.strip()]
    assert len(entries) >= 1

    # CRITICAL: at least one entry must show entities_redacted > 0
    assert any(e.get("entities_redacted", 0) > 0 for e in entries), (
        "No entry shows entities_redacted > 0 — redaction not passed to wrapper"
    )
    assert any(e.get("run_ids_redacted", 0) > 0 for e in entries), (
        "No entry shows run_ids_redacted > 0"
    )
