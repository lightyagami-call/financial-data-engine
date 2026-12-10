"""
Cleaner registry — apply rules, log every fix (doc §4.9).
Type unification at end: mixed str+float → single type.
"""

from typing import Callable, Any
import polars as pl

from src.fde.audit.fix_log import CellFix
from src.fde.pipeline.cleaner.rules import (
    rule_currency_strip, rule_paren_negative, rule_ref_error,
    rule_lakh_thousand, rule_comma_strip,
)


RuleFn = Callable[[Any], tuple[Any, bool]]

DEFAULT_RULES: list[tuple[str, RuleFn]] = [
    ("currency_strip", rule_currency_strip),
    ("paren_negative", rule_paren_negative),
    ("ref_error", rule_ref_error),
    ("lakh_thousand", rule_lakh_thousand),
    ("comma_strip", rule_comma_strip),
]


def _unify_types(df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
    """Column ko Float64 try karo, phir Int64, warna Utf8."""
    for col in columns:
        if col not in df.columns:
            continue
        for dtype in (pl.Float64, pl.Int64):
            try:
                df = df.with_columns(pl.col(col).cast(dtype, strict=True))
                break
            except Exception:
                continue
        else:
            try:
                df = df.with_columns(pl.col(col).cast(pl.Utf8, strict=False))
            except Exception:
                pass
    return df


def apply_cleaner(
    df: pl.DataFrame,
    columns: list[str],
    run_id: str,
    rules: list[tuple[str, RuleFn]] | None = None,
) -> tuple[pl.DataFrame, list[CellFix]]:
    """Har cell pe rules chalao, har applied rule ka fix log karo."""
    rules = rules or DEFAULT_RULES
    fixes: list[CellFix] = []
    records = df.to_dicts()

    for row_idx, rec in enumerate(records, start=1):
        for col in columns:
            if col not in rec:
                continue
            value = rec[col]
            for rule_name, rule_fn in rules:
                new_val, applied = rule_fn(value)
                if applied:
                    fixes.append(CellFix(
                        run_id=run_id,
                        source_row=row_idx,
                        source_col=col,
                        before=str(value) if value is not None else "",
                        after=str(new_val) if new_val is not None else "",
                        rule=rule_name,
                    ))
                    value = new_val
            rec[col] = value

    if not records:
        return df, fixes

    try:
        new_df = pl.DataFrame(records, infer_schema_length=None)
    except Exception:
        for rec in records:
            for k in rec:
                if rec[k] is not None:
                    rec[k] = str(rec[k])
        new_df = pl.DataFrame(
            records, schema={c: pl.Utf8 for c in records[0].keys()}
        )

    new_df = _unify_types(new_df, columns)
    return new_df, fixes
