"""Cleaner rules tests — doc §3."""

import polars as pl
import pytest

from src.fde.pipeline.cleaner import apply_cleaner


def _run(values: list[str]) -> tuple[pl.DataFrame, list]:
    df = pl.DataFrame({"amount": values})
    return apply_cleaner(df, ["amount"], run_id="test_run")


def test_paren_negative():
    df, fixes = _run(["(500)"])
    assert df["amount"].to_list() == [-500.0]
    assert any(f.rule == "paren_negative" for f in fixes)


def test_ref_error_to_null():
    df, fixes = _run(["#REF!"])
    assert df["amount"].to_list() == [None]
    assert any(f.rule == "ref_error" for f in fixes)


def test_currency_strip_then_comma():
    df, fixes = _run(["$1,234.56"])
    assert df["amount"].to_list()[0] == pytest.approx(1234.56)
    # Both currency_strip and comma_strip fired
    rules_used = {f.rule for f in fixes}
    assert "currency_strip" in rules_used
    assert "comma_strip" in rules_used


def test_lakh():
    df, fixes = _run(["12 lakh"])
    assert df["amount"].to_list() == [1_200_000.0]
    assert any(f.rule == "lakh_thousand" for f in fixes)


def test_thousand_suffix():
    df, fixes = _run(["5k", "12.5 thousand"])
    assert df["amount"].to_list() == [5000.0, 12500.0]


def test_crore():
    df, _ = _run(["1.5 crore"])
    assert df["amount"].to_list() == [15_000_000.0]


def test_comma_indian_format():
    df, _ = _run(["1,23,456.78"])
    assert df["amount"].to_list()[0] == pytest.approx(123456.78)


def test_mixed_types_coerced():
    """'(500)' + '1000' — both become numeric after unify_types."""
    df, _ = _run(["(500)", "1000"])
    vals = df["amount"].to_list()
    assert vals[0] == -500.0
    assert vals[1] == 1000.0


def test_no_clean_needed():
    df, fixes = _run(["1000"])
    assert df["amount"].to_list() == [1000.0]  # unified to numeric
    assert len(fixes) == 0  # no rule fired


def test_fix_log_has_before_after():
    _, fixes = _run(["(500)"])
    assert len(fixes) == 1
    assert fixes[0].before == "(500)"
    assert fixes[0].after == "-500.0"
    assert fixes[0].rule == "paren_negative"
