"""Contract v1 tests — doc §4.7."""

from datetime import date
import pytest
from pydantic import ValidationError

from src.fde.contract import CONTRACT_VERSION, HandoffManifest, ControlTotal


def _valid_manifest(**overrides):
    base = dict(
        run_id="run_001",
        engine_version="0.1.0",
        coa_version="1.0.0",
        recipe_hash="abc123",
        input_hash="def456",
        source_type="pnl",
        grain="ledger_line",
        period_range=(date(2024, 1, 1), date(2024, 12, 31)),
        row_counts={"detail": 100, "total": 5, "blank": 2},
        checks_passed={"control_totals_match": True},
        paths={"ledger": "outputs/run_001/ledger.parquet"},
        data_provenance="synthetic",
    )
    base.update(overrides)
    return HandoffManifest(**base)


def test_contract_version_present():
    assert CONTRACT_VERSION == "1.2.0"


def test_valid_manifest_roundtrip():
    m = _valid_manifest()
    assert m.contract_version == CONTRACT_VERSION
    assert m.source_type == "pnl"
    assert m.supersedes_run_id is None


def test_invalid_source_type_rejected():
    with pytest.raises(ValidationError):
        _valid_manifest(source_type="payroll")


def test_invalid_provenance_rejected():
    with pytest.raises(ValidationError):
        _valid_manifest(data_provenance="real_raw")


def test_control_totals_optional():
    m = _valid_manifest()
    assert m.control_totals == []


def test_control_total_pass_flag():
    ct = ControlTotal(name="total_revenue", expected=1000.0, actual=1000.0, passed=True)
    assert ct.passed is True
