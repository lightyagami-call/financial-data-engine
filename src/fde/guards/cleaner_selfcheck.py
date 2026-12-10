"""Cleaner self-check — verify cleaner output after every run."""
from dataclasses import dataclass

import polars as pl


class CleanerSelfCheckError(Exception):
    """Cleaner produced suspicious output. HALT."""


@dataclass
class CleanerIssue:
    row_idx: int
    column: str
    before: str
    after: str
    issue: str


def verify_cleaner_output(
    clean_df: pl.DataFrame,
    amount_column: str,
    cell_fixes: list,
    sample_size: int = 100,
) -> list[CleanerIssue]:
    """Post-cleaner verification. Raises on fatal."""
    issues: list[CleanerIssue] = []

    # CHECK 0: Empty df — gate handles this, self-check skips
    if clean_df.height == 0:
        return issues

    # CHECK 1: Amount column must be numeric
    if amount_column not in clean_df.columns:
        raise CleanerSelfCheckError(
            f"Amount column '{amount_column}' missing from cleaner output"
        )

    dtype = clean_df[amount_column].dtype
    numeric_dtypes = (pl.Float64, pl.Float32, pl.Int64, pl.Int32)
    if dtype not in numeric_dtypes:
        offenders = []
        for idx, v in enumerate(clean_df[amount_column].to_list()):
            if v is None or isinstance(v, (int, float)):
                continue
            offenders.append((idx, str(v)[:40]))
            if len(offenders) >= 5:
                break
        raise CleanerSelfCheckError(
            f"Cleaner output dtype={dtype} (not numeric). "
            f"Sample leftovers: {offenders}. Rules missing."
        )

    # CHECK 2: Logged fixes produce parseable 'after'
    for fix in cell_fixes[:sample_size]:
        after = fix.after
        if after == "":
            continue
        try:
            float(after)
        except (ValueError, TypeError):
            issues.append(CleanerIssue(
                row_idx=fix.source_row,
                column=fix.source_col,
                before=fix.before,
                after=after,
                issue=f"Non-numeric '{after}' from '{fix.before}' via '{fix.rule}'",
            ))

    # CHECK 3: No NaN/Inf
    if dtype in (pl.Float64, pl.Float32):
        bad = clean_df.filter(
            pl.col(amount_column).is_nan() | pl.col(amount_column).is_infinite()
        )
        if bad.height > 0:
            raise CleanerSelfCheckError(
                f"Cleaner introduced {bad.height} NaN/Inf values. "
                f"Check regex divide-by-zero."
            )

    return issues
