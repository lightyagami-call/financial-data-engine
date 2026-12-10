"""M1 (GL) against the finance-factory answer key, tiny tune sample. Provenance: synthetic, DEVELOPMENT-set scores."""
from pathlib import Path
import pytest
from benchmarks.factory_gl import main as score
from src.fde.tables.gl import cell_minor, canon_jid

D = Path("corpus/finance_factory_tune_tiny")
pytestmark = pytest.mark.skipif(not (D / "raw_gl_journals.csv").exists(), reason="sample not present")


def test_posted_books_are_correct_except_the_labelled_undetectable_drift():
    r = score(str(D))
    k = r["keys"]
    assert k.get("repaired_wrong", 0) == 0 and k.get("double_post", 0) == 0                  # never a wrong repair, never double-posted
    assert k.get("silent", 0) == r["by_bug"].get("undetectable_by_rule", {}).get("silent", 0)  # every silent row is the labelled undetectable class
    assert r["false_positive_keys"] <= 5                                                      # clean entries are not quarantined (ambiguous near-duplicates aside)
    assert k["accepted"] + k["repaired_ok"] > 0.9 * sum(k.values())


@pytest.mark.parametrize("raw,val,kinds", [("$206.40", 20640, {"currency-token", "major-unit"}), ("684,00", 68400, {"decimal-comma", "major-unit"}),
                                           ("7,128", 7128, {"thousands"}), ("0\\x00\\x07", 0, {"escape-tail"}), ("(1,160)", -1160, {"parentheses", "thousands"}),
                                           ("324.00 EUR", 32400, {"currency-token", "major-unit"}), ("-26028", -26028, {"sign"}), ("  5\t", 5, {"control", "padding"})])
def test_cell_formats(raw, val, kinds):
    v, k = cell_minor(raw)
    assert v == val and kinds <= set(k)


@pytest.mark.parametrize("raw", ["N/A", "TBD", "null", "NaN", "inf", "12.3.4", "abc"])
def test_unusable_cells_are_none(raw):
    assert cell_minor(raw)[0] is None


def test_canonical_journal_id():
    assert canon_jid("jrn-0000049") == canon_jid("JRN-0000049-DUP") == "JRN-0000049"
