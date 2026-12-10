"""Injector tests — doc §5.1."""

from src.fde.synthetic.injector import generate_messy_pnl


def test_injector_deterministic(tmp_path):
    p1, t1 = generate_messy_pnl(42, 5, output_path=tmp_path / "a.xlsx")
    p2, t2 = generate_messy_pnl(42, 5, output_path=tmp_path / "b.xlsx")
    assert [(t.source_row, t.raw_label, str(t.raw_amount)) for t in t1] == \
           [(t.source_row, t.raw_label, str(t.raw_amount)) for t in t2]


def test_injector_different_seeds_differ(tmp_path):
    p1, t1 = generate_messy_pnl(42, 10, output_path=tmp_path / "a.xlsx")
    p2, t2 = generate_messy_pnl(43, 10, output_path=tmp_path / "b.xlsx")
    sig1 = [(t.raw_label, str(t.raw_amount)) for t in t1]
    sig2 = [(t.raw_label, str(t.raw_amount)) for t in t2]
    assert sig1 != sig2


def test_injector_creates_readable_file(tmp_path):
    path, truths = generate_messy_pnl(42, 5, output_path=tmp_path / "x.xlsx")
    assert path.exists()
    assert len(truths) == 5


def test_injector_only_clean(tmp_path):
    path, truths = generate_messy_pnl(42, 5, output_path=tmp_path / "clean.xlsx", only_clean=True)
    assert all(t.expected_kind == "resolved" for t in truths)
    assert all(t.injected_mess == "clean_int" for t in truths)


def test_injector_source_rows_correct(tmp_path):
    """First data row is Excel row 3 (1 title + 1 header + data)."""
    path, truths = generate_messy_pnl(42, 3, output_path=tmp_path / "x.xlsx")
    assert truths[0].source_row == 3
    assert truths[1].source_row == 4
    assert truths[2].source_row == 5


def test_injector_ref_error_forces_exact_label(tmp_path):
    """ref_error pairs only with exact labels (unambiguity)."""
    # Generate many rows, find a ref_error
    for seed in range(20):
        path, truths = generate_messy_pnl(seed, 30, output_path=tmp_path / f"s{seed}.xlsx")
        ref_rows = [t for t in truths if t.injected_mess == "ref_error"]
        if ref_rows:
            assert all(t.raw_label == "Sales" for t in ref_rows)
            return
