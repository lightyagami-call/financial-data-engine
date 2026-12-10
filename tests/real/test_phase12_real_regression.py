"""Phase 1-2 REAL data (Apple 10-K CF, Finch HUD BS/IS, Coca-Cola P&L): current code must reproduce the saved real baselines."""
from pathlib import Path
import pytest
from benchmarks import real_regression

need = [Path("data/raw/open10k/aapl_cf_long.xlsx"), Path("outputs/apple_cf_v1/ledger.parquet")]
pytestmark = pytest.mark.skipif(not all(p.exists() for p in need), reason="real Phase 1-2 data/baselines not present")


def test_real_phase12_runs_reproduce_baselines_with_no_crash_no_fail_no_new_warnings():
    pytest.importorskip("xlsxwriter")
    for r in real_regression.run():
        assert r["status"] == "ok", r
        assert r["identical"] is True, r
        assert r["gate"] in ("PASS", "PASS_WITH_WARNINGS"), r
        assert r["failed_checks"] == [], r
