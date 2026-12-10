"""Test blind structured export (NO clean_* or truth_* answer keys present)."""
import csv
import json
import shutil
from pathlib import Path
import pytest
from src.fde.tables.export import run_export

D = Path("corpus/finance_factory_tune_tiny")
pytestmark = pytest.mark.skipif(not (D / "raw_invoices.csv").exists(), reason="tiny sample not present")


def test_blind_export_without_answer_keys(tmp_path):
    raw_only = tmp_path / "raw_only"
    raw_only.mkdir()
    for p in D.glob("raw_*"):
        shutil.copy(p, raw_only / p.name)
    for p in D.glob("fx_rates*.csv"):
        shutil.copy(p, raw_only / p.name)

    out_dir = tmp_path / "out"
    manifest = run_export(raw_only, out_dir)
    assert manifest["answer_keys_used"] is False
    assert (out_dir / "manifest.json").exists()
    assert (out_dir / "ties_report.json").exists()

    for tbl in ("gl_journals", "invoices", "payments", "credit_notes", "mrr_panel", "budget_plan",
                "pnl_statement", "balance_sheet", "cash_flow", "trial_balance"):
        s = manifest["tables"][tbl]
        assert s["accepted"] + s["repaired"] + s["quarantined"] == s["total_rows"]
        assert (out_dir / "posted" / f"{tbl}.csv").exists()
        assert (out_dir / "quarantined" / f"{tbl}.csv").exists()
        assert (out_dir / "repairs" / f"{tbl}_repairs.csv").exists()
        with open(out_dir / "quarantined" / f"{tbl}.csv", newline="", encoding="utf-8") as f:
            q_rows = list(csv.DictReader(f))
            assert len(q_rows) == s["quarantined"]
        with open(out_dir / "posted" / f"{tbl}.csv", newline="", encoding="utf-8") as f:
            p_rows = list(csv.DictReader(f))
            assert len(p_rows) + s["audit_review"] == s["accepted"] + s["repaired"]

    ties = json.loads((out_dir / "ties_report.json").read_text(encoding="utf-8"))
    assert "pnl_ni_eq_cf_ni" in ties and "bs_cash_eq_cf_end_cash" in ties
