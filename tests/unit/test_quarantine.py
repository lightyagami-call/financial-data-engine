"""Quarantine writer tests — doc §4.9."""

import polars as pl
from src.fde.pipeline.gate import QuarantineRow, write_quarantine


def test_write_quarantine_basic(tmp_path):
    rows = [
        QuarantineRow(run_id="r1", source_row=5, source_label="Revenu",
                      method="fuzzy", top_candidate="Revenue", top_score=0.92,
                      candidates=[{"name": "Revenue", "score": 0.92}],
                      reason="needs_approval"),
    ]
    path = write_quarantine(rows, tmp_path)
    df = pl.read_parquet(path)
    assert df.height == 1
    assert df["source_label"][0] == "Revenu"
    assert df["reason"][0] == "needs_approval"


def test_write_quarantine_empty(tmp_path):
    path = write_quarantine([], tmp_path)
    df = pl.read_parquet(path)
    assert df.height == 0
    assert "source_label" in df.columns


def test_write_quarantine_candidates_serialized(tmp_path):
    rows = [QuarantineRow(
        run_id="r1", source_row=1, source_label="X", method="fuzzy",
        candidates=[{"name": "A", "score": 0.9}, {"name": "B", "score": 0.5}],
        reason="needs_approval",
    )]
    df = pl.read_parquet(write_quarantine(rows, tmp_path))
    assert "A" in df["candidates_json"][0]
    assert "B" in df["candidates_json"][0]
