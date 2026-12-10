"""End-to-end pipeline tests — doc §4.3."""

from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from src.fde.pipeline.run import (
    run_pipeline, PipelineConfig, PipelineResult,
)
from src.fde.pipeline.mapper import COAEntry
from src.fde.pipeline.gate import Gate


def _make_xlsx(tmp_path, rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["P&L FY2024"])
    ws.append(["Account", "Amount"])
    for label, amount in rows:
        ws.append([label, amount])
    p = tmp_path / "pl.xlsx"
    wb.save(p)
    return p


def _coa():
    return [
        COAEntry("4000", "Revenue", aliases=["Sales"]),
        COAEntry("5000", "Cost of Goods Sold", aliases=["COGS"]),
    ]


def _config():
    return PipelineConfig(
        label_column="Account", amount_column="Amount",
        entity="ACME_IN", period=date(2024, 12, 31),
        measure_type="flow", data_provenance="synthetic",
    )


def test_pipeline_all_resolved_pass(tmp_path):
    f = _make_xlsx(tmp_path, [("Sales", 1000), ("COGS", 300)])
    result = run_pipeline(
        file_path=f, run_id="r1", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    assert result.gate == Gate.PASS
    assert result.quarantine_count == 0
    assert result.ledger_df.height == 2
    assert result.ledger_path.exists()
    assert result.manifest_path.exists()


def test_pipeline_fuzzy_approved(tmp_path):
    f = _make_xlsx(tmp_path, [("Sales", 1000), ("Revenu", 500)])
    result = run_pipeline(
        file_path=f, run_id="r2", config=_config(), coa=_coa(),
        approvals={"Revenu": "adesh"},
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    assert result.gate == Gate.PASS
    assert result.ledger_df.height == 2
    assert result.evidence_count == 2  # Sales alias + Revenu fuzzy+approval


def test_pipeline_fuzzy_promoted(tmp_path):
    f = _make_xlsx(tmp_path, [("Sales", 1000), ("Revenu", 500)])
    coa = _coa()
    result = run_pipeline(
        file_path=f, run_id="r3", config=_config(), coa=coa,
        promotions={"Revenu": "4000"},
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    assert result.gate == Gate.PASS
    assert result.ledger_df.height == 2
    # promotion mutates COA in-place
    assert "Revenu" in coa[0].aliases


def test_pipeline_fuzzy_unapproved_quarantine(tmp_path):
    f = _make_xlsx(tmp_path, [
        ("Sales", 100), ("COGS", 100), ("Sales", 100), ("COGS", 100),
        ("Sales", 100), ("COGS", 100), ("Sales", 100), ("COGS", 100),
        ("Sales", 100), ("COGS", 100), ("Revenu", 100),
    ])
    result = run_pipeline(
        file_path=f, run_id="r4", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    # 1 fuzzy unapproved out of 11 = 9% < 10% -> WARN
    assert result.gate == Gate.PASS_WITH_WARNINGS
    assert result.quarantine_count == 1
    assert result.ledger_df.height == 10


def test_pipeline_many_unresolved_fail(tmp_path):
    f = _make_xlsx(tmp_path, [
        ("Sales", 100), ("Nonsense A", 50), ("Nonsense B", 50),
        ("Nonsense C", 50), ("Nonsense D", 50),
    ])
    result = run_pipeline(
        file_path=f, run_id="r5", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    assert result.gate == Gate.FAIL
    assert result.quarantine_count == 4
    assert result.ledger_df.height == 1


def test_pipeline_empty_fail(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Account", "Amount"])
    p = tmp_path / "empty.xlsx"
    wb.save(p)
    result = run_pipeline(
        file_path=p, run_id="r6", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    assert result.gate == Gate.FAIL


def test_pipeline_manifest_roundtrip(tmp_path):
    from src.fde.pipeline.output.manifest_writer import read_manifest
    f = _make_xlsx(tmp_path, [("Sales", 1000)])
    result = run_pipeline(
        file_path=f, run_id="r7", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    m = read_manifest(result.manifest_path)
    assert m.run_id == "r7"
    assert m.data_provenance == "synthetic"
    assert m.row_counts["detail"] == 1
    assert m.checks_passed["no_silent_drops"] is True


def test_pipeline_quarantine_parquet_written(tmp_path):
    import polars as pl
    f = _make_xlsx(tmp_path, [("Sales", 1000), ("XYZ", 500)])
    result = run_pipeline(
        file_path=f, run_id="r8", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    qdf = pl.read_parquet(result.quarantine_path)
    assert qdf.height == 1
    assert qdf["source_label"][0] == "XYZ"
    assert qdf["reason"][0] == "unresolved"


def test_pipeline_ledger_columns(tmp_path):
    f = _make_xlsx(tmp_path, [("Sales", 1000)])
    result = run_pipeline(
        file_path=f, run_id="r9", config=_config(), coa=_coa(),
        out_dir=tmp_path / "out", approval_date=date(2026, 11, 1),
    )
    cols = result.ledger_df.columns
    assert "entity" in cols
    assert "account_code" in cols
    assert "amount_minor" in cols
    assert "measure_type" in cols
    assert "source_row" in cols
    # amount converted to minor units (paise)
    assert result.ledger_df["amount_minor"][0] == 100000
