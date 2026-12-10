"""CI sample of the synthetic sandbox v2 (answer-keyed dirty tables). Provenance: synthetic, DEVELOPMENT-set scores."""
import random
from collections import Counter
from pathlib import Path

import pytest

from benchmarks.sandbox_v2 import score
from src.fde.tables.core import read_csv, parse_with_conventions, learn_conventions, keeper_index, money, month_grain
from src.fde.tables.invoices import validate_invoices
from src.fde.tables.fpna import validate_fpna
from src.fde.tables.saas import validate_saas

D = Path("corpus/synthetic_sandbox_v2_sample")
pytestmark = pytest.mark.skipif(not (D / "raw_invoices.csv").exists(), reason="sample not present")
JOBS = {"invoices": ("raw_invoices", "truth_invoices", validate_invoices),
        "fpna_budget": ("raw_fpna_budget", "truth_fpna_budget", validate_fpna),
        "saas_panel": ("raw_saas_panel", "truth_saas_panel", validate_saas)}


@pytest.mark.parametrize("name", JOBS)
def test_no_silent_corruption_no_false_positives_full_detection(name):
    raw_f, tr_f, fn = JOBS[name]
    raw, truth = read_csv(D / f"{raw_f}.csv"), read_csv(D / f"{tr_f}.csv")
    per, clean, *_ = score(name, raw, truth, fn(raw))
    assert sum(v["silent"] + v["repaired_wrong"] for v in per.values()) == 0, {k: dict(v) for k, v in per.items()}
    assert clean["quarantined"] == 0 and clean["repaired"] == 0                       # clean rows are never touched
    n = sum(v["n"] - v["noop"] for v in per.values())
    assert sum(v["detected"] for v in per.values()) == n                              # every non-no-op dirty row flagged


@pytest.mark.parametrize("name", ["invoices", "saas_panel"])
def test_row_order_does_not_change_outcomes(name):
    raw_f, tr_f, fn = JOBS[name]
    raw, truth = read_csv(D / f"{raw_f}.csv"), read_csv(D / f"{tr_f}.csv")
    idx = list(range(len(raw))); random.Random(3).shuffle(idx)
    per, clean, *_ = score(name, [raw[i] for i in idx], [truth[i] for i in idx], fn([raw[i] for i in idx]))
    assert sum(v["silent"] + v["repaired_wrong"] for v in per.values()) == 0 and clean["quarantined"] + clean["repaired"] == 0


def test_fpna_identical_duplicate_rows_are_order_independent_at_set_level():
    raw = read_csv(D / "raw_fpna_budget.csv")
    a = validate_fpna(raw); idx = list(range(len(raw))); random.Random(5).shuffle(idx); b = validate_fpna([raw[i] for i in idx])
    cnt = lambda rs: Counter((r.decision, r.quarantine) for r in rs)
    assert cnt(a) == cnt(b)                                                              # same number kept / repaired / quarantined per reason
    vals = lambda rs: Counter((r.raw["budget_line_id"].removesuffix("-DUP"), str(r.out.get("actual_amount"))) for r in rs if r.decision != "quarantined")
    assert vals(a) == vals(b)                                                            # and the SAME accepted values


def test_dash_dates_are_month_first_slash_dates_are_day_first_learned_from_data():
    vals = ["22/01/2025"] * 30 + ["12-25-2023"] * 30 + ["12-11-2023", "03/04/2024"]
    conv = learn_conventions(vals)
    assert conv == {"/": "DMY", "-": "MDY"}
    assert str(parse_with_conventions("12-11-2023", conv)) == "2023-12-11" and str(parse_with_conventions("03/04/2024", conv)) == "2024-04-03"
    assert learn_conventions(["01/02/2024"] * 40) == {}                                  # no unambiguous evidence => no convention => quarantine


def test_month_grain_resolves_by_day_one_and_refuses_when_not_unique():
    assert str(month_grain("12-01-2023")) == "2023-12-01" and str(month_grain("01/05/2023")) == "2023-05-01"
    with pytest.raises(Exception):
        month_grain("12/05/2023")                                                        # neither reading is day 1


def test_money_formats_and_missing_tokens():
    from decimal import Decimal
    assert money("1234,56") == Decimal("1234.56") and money("$1,234.50") == Decimal("1234.50") and money("(5.00)") == Decimal("-5.00")
    assert money("EUR 17.00 ") == 17 and money("N/A") is None and money("TBD") is None


def test_keeper_is_the_canonical_id_regardless_of_order():
    ids = ["inv-1", "INV-1"]
    assert keeper_index(ids, str.upper)["INV-1"] == 1 and keeper_index(ids[::-1], str.upper)["INV-1"] == 0
