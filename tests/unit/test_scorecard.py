"""Scorecard tests — doc §5.1, §5.2."""

from src.fde.synthetic.scorecard import score_seed, run_scorecard


def test_scorecard_clean_perfect_accuracy():
    result = run_scorecard(n_seeds=3, n_rows=10, only_clean=True)
    assert result["accuracy"] == 1.0
    assert result["silent_drop"] == 0
    assert result["wrong_value"] == 0
    assert result["false_quarantine"] == 0
    assert result["false_resolution"] == 0


def test_scorecard_no_silent_drops_messy():
    """Critical safety: silent_drop must be 0 even with messy data."""
    result = run_scorecard(n_seeds=5, n_rows=20)
    assert result["silent_drop"] == 0


def test_scorecard_no_wrong_values_messy():
    result = run_scorecard(n_seeds=5, n_rows=20)
    assert result["wrong_value"] == 0


def test_scorecard_accuracy_high_messy():
    """Expectations include quarantine -> accuracy should be 100%."""
    result = run_scorecard(n_seeds=5, n_rows=20)
    assert result["accuracy"] == 1.0


def test_scorecard_per_seed_breakdown():
    result = run_scorecard(n_seeds=3, n_rows=10, only_clean=True)
    assert len(result["per_seed"]) == 3
    for s in result["per_seed"]:
        assert s.total == 10
        assert s.correct == 10


def test_scorecard_deterministic():
    r1 = score_seed(seed=42, n_rows=15)
    r2 = score_seed(seed=42, n_rows=15)
    assert r1.accuracy == r2.accuracy
    assert r1.silent_drop == r2.silent_drop
    assert r1.wrong_value == r2.wrong_value


def test_scorecard_approval_increases_resolution():
    """Fuzzy labels with approval -> more ledger rows (fewer quarantined)."""
    seed = 0
    # Find a seed that has fuzzy labels
    from src.fde.synthetic.injector import generate_messy_pnl
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        _, truths = generate_messy_pnl(seed, 30, output_path=Path(tmp) / "x.xlsx")
    has_fuzzy = any(t.raw_label == "Revenu" for t in truths)

    without = score_seed(seed=seed, n_rows=30)
    with_approval = score_seed(
        seed=seed, n_rows=30, approvals={"Revenu": "tester"},
    )
    if has_fuzzy:
        assert with_approval.resolved_count >= without.resolved_count


def test_scorecard_matches_doc_synthetic_claim():
    """Mimic doc §3: '0 wrong values and 0 silent drops'."""
    result = run_scorecard(n_seeds=10, n_rows=20)
    assert result["silent_drop"] == 0
    assert result["wrong_value"] == 0
    assert result["false_resolution"] == 0
