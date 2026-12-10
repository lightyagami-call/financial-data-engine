"""Auditor + tie gate + encoding fallback (blind: the engine never sees clean_/truth_ files)."""
import json
import shutil
from pathlib import Path

import pytest

from benchmarks.factory_audit_score import score
from src.fde.tables.auditor import audit_table
from src.fde.tables.core import RowResult
from src.fde.tables.export import run_export

D = Path("corpus/finance_factory_tune_tiny")
needs_corpus = pytest.mark.skipif(not (D / "raw_invoices.csv").exists(), reason="tiny sample not present")


def _rows(over=None, n=80):
    rows = [{"status": "OK" if i % 4 else "FAIL", "amount": str(100 + i), "row_uid": f"U{i}"} for i in range(n)]
    for i, patch in (over or {}).items():
        rows[i].update(patch)
    return rows


def _results(raw):
    return [RowResult(i, r).finish() for i, r in enumerate(raw)]


def test_rare_vocabulary_value_is_held_not_posted():
    raw = _rows({7: {"status": "PAID"}})
    held, rep = audit_table(raw, _results(raw), dict(enumerate(raw)))
    assert 7 in held and "audit_rare_value:status=PAID" in held[7]
    assert len(held) == 1 and rep["conservation_ok"]


def test_clean_table_holds_nothing():
    raw = _rows()
    held, rep = audit_table(raw, _results(raw), dict(enumerate(raw)))
    assert not held and rep["conservation_ok"]


def test_unlogged_change_is_held():
    raw = _rows()
    final = {i: dict(r) for i, r in enumerate(raw)}
    final[3]["amount"] = "999"            # value changed with no repair-log entry
    held, _ = audit_table(raw, _results(raw), final)
    assert "audit_unlogged_change:amount" in held[3]


def test_conservation_breach_is_reported():
    raw = _rows()
    held, rep = audit_table(raw, _results(raw)[:-1], {})
    assert rep["conservation_ok"] is False


def test_double_post_is_held():
    raw = _rows()
    raw[10] = dict(raw[9], row_uid="U10")
    held, _ = audit_table(raw, _results(raw), dict(enumerate(raw)))
    assert "audit_double_post" in held[10]


@needs_corpus
def test_tie_gate_makes_single_cell_ties_exact_and_limits_wrong_posted(tmp_path):
    raw_only = tmp_path / "raw"
    raw_only.mkdir()
    for p in list(D.glob("raw_*.csv")) + list(D.glob("fx_rates*.csv")):
        shutil.copy(p, raw_only / p.name)
    m = run_export(raw_only, tmp_path / "out")
    assert m["answer_keys_used"] is False
    ties = json.loads((tmp_path / "out" / "ties_report.json").read_text())
    for name in ("pnl_ni_eq_cf_ni", "pnl_depr_eq_cf_depr", "bs_cash_eq_cf_end_cash", "tb_closing_eq_bs",
                 "tb_movement_eq_pnl", "budget_actuals_eq_pnl"):
        assert ties[name]["fails"] == 0, name
    for t, s in m["tables"].items():
        assert s["audit"]["conservation_ok"], t
        assert s["posted"] + s["audit_review"] == s["accepted"] + s["repaired"], t
    sc = score(tmp_path / "out", D)
    total_wrong = sum(s["posted_wrong"] + s["posted_extra"] for s in sc.values())
    total_false_hold = sum(s["review_clean_false_hold"] for s in sc.values())
    # regression guards (tune sample, CSV input): was 42 wrong posted without the auditor; 24 with it
    assert total_wrong <= 30
    assert total_false_hold <= 40


@needs_corpus
def test_cp1252_csv_is_read_and_reported(tmp_path):
    raw_only = tmp_path / "raw"
    raw_only.mkdir()
    for p in list(D.glob("raw_*.csv")) + list(D.glob("fx_rates*.csv")):
        shutil.copy(p, raw_only / p.name)
    p = raw_only / "raw_invoices.csv"
    text = p.read_text(encoding="utf-8-sig").replace("CUST-", "Café-", 1)
    p.write_bytes(text.encode("cp1252"))
    m = run_export(raw_only, tmp_path / "out")
    assert any(f.endswith("raw_invoices.csv") for f in m["encoding_fallbacks_cp1252"])
