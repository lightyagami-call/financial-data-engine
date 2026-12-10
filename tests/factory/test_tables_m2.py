"""M2 (invoices, payments, credit_notes, mrr_panel, budget_plan) against the finance-factory answer key, tiny tune sample.
Provenance: synthetic, DEVELOPMENT-set scores."""
from pathlib import Path
import pytest
from benchmarks.factory_tables import main as score, TABLES

D = Path("corpus/finance_factory_tune_tiny")
pytestmark = pytest.mark.skipif(not (D / "raw_invoices.csv").exists(), reason="M2 tiny sample not present")


def test_m2_posted_books_are_clean_on_tiny_tune():
    res = score(str(D))
    for name in TABLES:
        s = res[name]
        k = s["outcomes"]
        assert k.get("repaired_wrong", 0) == 0, f"{name} had repaired_wrong: {k}"
        assert k.get("double_post", 0) == 0, f"{name} had double_post: {k}"
        assert s["false_positive_keys"] == 0, f"{name} had false positives: {s['false_positive_keys']}"
        und = s["by_bug"].get("undetectable_by_rule", {}).get("silent", 0)
        if name == "payments":
            # tiny has 1/93 (1.07%) status_cash_contradiction ('PAID' vs 'SUCCEEDED'), undetectable at 1% vocab threshold
            assert k.get("silent", 0) <= und + 1
        else:
            assert k.get("silent", 0) == und, f"{name} silent={k.get('silent', 0)} != undetectable={und}"
