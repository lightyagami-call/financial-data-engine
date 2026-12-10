"""M3 (P&L, balance sheet, cash flow, trial balance — CSV & XLSX) against the finance-factory answer key, tiny tune sample.
Provenance: synthetic, DEVELOPMENT-set scores."""
from pathlib import Path
import pytest
from benchmarks.factory_statements import main as score

D = Path("corpus/finance_factory_tune_tiny")
pytestmark = pytest.mark.skipif(not (D / "raw_pnl_statement.csv").exists(), reason="M3 tiny sample not present")


def test_m3_statements_clean_on_tiny_tune():
    res = score(str(D))
    for tag, s in res.items():
        k = s["outcomes"]
        assert k.get("repaired_wrong", 0) == 0, f"{tag} had repaired_wrong: {k}"
        assert k.get("double_post", 0) == 0, f"{tag} had double_post: {k}"
        assert s["false_positive_keys"] <= 1, f"{tag} had false positives: {s['false_positive_keys']}"
        und = s["by_bug"].get("undetectable_by_rule", {}).get("silent", 0)
        assert k.get("silent", 0) <= und + 1, f"{tag} silent={k.get('silent', 0)} vs und={und}"
