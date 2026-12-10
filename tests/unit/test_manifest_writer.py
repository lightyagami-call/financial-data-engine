"""Manifest writer tests — doc §4.7."""

from datetime import date
from pathlib import Path
import json

from src.fde.contract import HandoffManifest, ControlTotal
from src.fde.pipeline.output.manifest_writer import (
    write_manifest, read_manifest, hash_file, hash_recipe,
)


def _manifest():
    return HandoffManifest(
        run_id="run_2026_10_30_001",
        engine_version="0.1.0",
        coa_version="1.0.0",
        recipe_hash="abc123",
        input_hash="def456",
        source_type="pnl",
        grain="ledger_line",
        period_range=(date(2024, 1, 1), date(2024, 12, 31)),
        row_counts={"detail": 100, "total": 5, "blank": 2, "quarantined": 0},
        control_totals=[
            ControlTotal(name="total_revenue", expected=1000.0, actual=1000.0, passed=True),
        ],
        checks_passed={"control_totals_match": True, "no_silent_drops": True},
        paths={"ledger": "outputs/run_2026_10_30_001/ledger.parquet"},
        data_provenance="synthetic",
    )


def test_write_manifest_creates_file(tmp_path):
    m = _manifest()
    path = write_manifest(m, tmp_path)
    assert path.exists()
    assert path.name == "manifest.json"


def test_manifest_roundtrip(tmp_path):
    m = _manifest()
    path = write_manifest(m, tmp_path)
    loaded = read_manifest(path)
    assert loaded.run_id == m.run_id
    assert loaded.source_type == "pnl"
    assert loaded.data_provenance == "synthetic"
    assert loaded.row_counts["detail"] == 100


def test_manifest_json_is_sorted(tmp_path):
    """Deterministic JSON — git diff friendly."""
    m = _manifest()
    path = write_manifest(m, tmp_path)
    raw = path.read_text()
    data = json.loads(raw)
    keys = list(data.keys())
    assert keys == sorted(keys)


def test_manifest_contains_contract_version(tmp_path):
    path = write_manifest(_manifest(), tmp_path)
    data = json.loads(path.read_text())
    assert data["contract_version"] == "1.2.0"


def test_hash_file_deterministic(tmp_path):
    f = tmp_path / "input.xlsx"
    f.write_bytes(b"fake excel bytes")
    h1 = hash_file(f)
    h2 = hash_file(f)
    assert h1 == h2
    assert len(h1) == 64  # sha256 hex


def test_hash_file_changes_with_content(tmp_path):
    f = tmp_path / "input.xlsx"
    f.write_bytes(b"v1")
    h1 = hash_file(f)
    f.write_bytes(b"v2")
    h2 = hash_file(f)
    assert h1 != h2


def test_hash_recipe(tmp_path):
    r = tmp_path / "recipe.json"
    r.write_text('{"a": 1}')
    h = hash_recipe(r)
    assert len(h) == 64


def test_manifest_period_serializes(tmp_path):
    path = write_manifest(_manifest(), tmp_path)
    data = json.loads(path.read_text())
    assert data["period_range"] == ["2024-01-01", "2024-12-31"]
