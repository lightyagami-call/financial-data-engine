"""CI-sized version of benchmarks/stress.py (full run: python -m benchmarks.stress --chaos --scale ...)."""
from pathlib import Path
import pytest

from benchmarks import stress

pytestmark = pytest.mark.skipif(not stress.REAL.exists(), reason="real corpus file not present")
CORRUPTING = {"unbalanced", "unknown_account", "sign_flip", "bad_date", "truncated"}
COSMETIC = {"text_money", "shuffled", "blank_rows", "shifted_header"}


def test_chaos_no_silent_corruption_and_everything_injected_is_flagged():
    res = stress.chaos(trials=3, seed=7)
    for r in res:
        assert r["silent_corruption"] == 0, r
        if r["defect"] in CORRUPTING | {"duplicate_entry"}:
            assert r["flagged"] == r["trials"], r
        if r["defect"] in COSMETIC:
            assert r["cosmetic_identical_books"] == r["trials"], r


def test_the_harness_itself_has_teeth(monkeypatch):
    """If the engine's entry-balance check is disabled, corruption MUST show up as silent — otherwise the benchmark is blind."""
    import src.fde.accounting.pipeline as P
    monkeypatch.setattr(P, "verify_entry_balance", lambda lines: [])
    res = {r["defect"]: r for r in stress.chaos(trials=3, seed=7) if r["defect"] in ("unbalanced", "sign_flip")}
    assert all(r["silent_corruption"] > 0 for r in res.values())


def test_scale_20k_lines_is_exact_and_fast_enough():
    r = stress.scale_one(20000)
    assert r["books_exact"] and r["identity_ok"] and r["journal_rows"] == r["lines"]
    assert r["lines_per_s"] > 8000          # generous floor (measured ~46k/s); catches accidental O(n^2)
