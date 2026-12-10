"""Audit writers tests — doc §4.9, §4.5."""

from datetime import date
import polars as pl
import pytest

from src.fde.audit import (
    CellFix, write_cell_fixes,
    RowDisposition, write_row_disposition,
    MappingEvidence, save_recipe, load_recipe,
)


def test_write_cell_fixes(tmp_path):
    fixes = [
        CellFix(run_id="r1", source_row=5, source_col="B",
                before="(500)", after="-500", rule="paren_negative"),
        CellFix(run_id="r1", source_row=6, source_col="C",
                before="#REF!", after="", rule="ref_error"),
    ]
    path = write_cell_fixes(fixes, tmp_path)
    assert path.exists()
    df = pl.read_parquet(path)
    assert df.height == 2
    assert df["rule"].to_list() == ["paren_negative", "ref_error"]


def test_write_cell_fixes_empty(tmp_path):
    path = write_cell_fixes([], tmp_path)
    df = pl.read_parquet(path)
    assert df.height == 0


def test_write_row_disposition(tmp_path):
    rows = [
        RowDisposition(run_id="r1", source_row=1, disposition="title"),
        RowDisposition(run_id="r1", source_row=2, disposition="detail"),
        RowDisposition(run_id="r1", source_row=3, disposition="blank", reason="empty"),
    ]
    path = write_row_disposition(rows, tmp_path)
    df = pl.read_parquet(path)
    assert df.height == 3
    assert df.filter(pl.col("disposition") == "detail").height == 1


def test_invalid_disposition_rejected():
    with pytest.raises(Exception):
        RowDisposition(run_id="r1", source_row=1, disposition="bogus")


def test_mapping_evidence_roundtrip(tmp_path):
    ev = [
        MappingEvidence(source_label="Sales", account_code="4000",
                        method="alias", score=1.0,
                        approver="adesh", approved_at=date(2026, 10, 30),
                        reviewer_signoff=True),
        MappingEvidence(source_label="Misc Sales", account_code="4090",
                        method="fuzzy+approval", score=0.82,
                        approver="adesh", approved_at=date(2026, 10, 30),
                        reviewer_signoff=False),
    ]
    path = save_recipe(ev, tmp_path / "recipe.json")
    assert path.exists()
    loaded = load_recipe(path)
    assert len(loaded) == 2
    assert loaded[1].score == 0.82
    assert loaded[1].method == "fuzzy+approval"


def test_score_bounds_enforced():
    with pytest.raises(Exception):
        MappingEvidence(source_label="x", account_code="1",
                        method="alias", score=1.5)


def test_fuzzy_approval_requires_approver():
    """Contract: fuzzy+approval without approver is invalid."""
    with pytest.raises(Exception, match="approver"):
        MappingEvidence(
            source_label="X", account_code="4000",
            method="fuzzy+approval", score=0.9,
            approved_at=date(2026, 10, 30),
        )


def test_fuzzy_approval_requires_approved_at():
    """Contract: fuzzy+approval without approved_at is invalid."""
    with pytest.raises(Exception, match="approved_at"):
        MappingEvidence(
            source_label="X", account_code="4000",
            method="fuzzy+approval", score=0.9,
            approver="adesh",
        )
