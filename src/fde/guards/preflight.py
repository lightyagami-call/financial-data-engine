"""Pre-flight checks — run BEFORE pipeline. Halt on red flags."""
import polars as pl


class PreflightError(Exception):
    """Halt pipeline — input has fatal structure problem."""


def preflight_check(
    df: pl.DataFrame,
    label_column: str,
    amount_column: str,
    max_label_length: int = 200,
) -> dict:
    """
    Catches bugs #2 (long label), #4 (missing column), #7 (float codes).
    Returns report dict. Raises PreflightError on fatal.
    """
    report = {"warnings": [], "stats": {}}

    # Skip on empty — let Gate handle (empty file = data problem, not structure)
    if df.height == 0:
        report["stats"]["empty"] = True
        return report

    # CHECK 1: columns exist
    missing = [c for c in (label_column, amount_column) if c not in df.columns]
    if missing:
        raise PreflightError(
            f"Missing columns {missing}. Available: {df.columns}. "
            f"Layout mismatch — wide vs long format? Multi-sheet mispicked?"
        )

    # CHECK 2: label column dtype
    label_dtype = df[label_column].dtype
    report["stats"]["label_dtype"] = str(label_dtype)
    if label_dtype in (pl.Float64, pl.Float32, pl.Int64, pl.Int32):
        report["warnings"].append(
            f"Label column '{label_column}' has numeric dtype {label_dtype}. "
            f"Values may read as '703.0'. Mapper should strip .0 — verify."
        )

    # CHECK 3: label length outliers
    label_lengths = [len(str(v)) for v in df[label_column].to_list() if v is not None]
    if label_lengths:
        max_len = max(label_lengths)
        report["stats"]["max_label_length"] = max_len
        if max_len > max_label_length:
            long_labels = [
                str(v)[:80] for v in df[label_column].to_list()
                if v is not None and len(str(v)) > max_label_length
            ][:3]
            raise PreflightError(
                f"Label length {max_len} > {max_label_length}. "
                f"Long labels: {long_labels}. Truncation risk."
            )

    # CHECK 4: numeric-looking codes in label
    labels = [str(v).strip() for v in df[label_column].to_list() if v is not None]
    numeric_count = sum(1 for v in labels if v.replace(".", "").replace("-", "").isdigit())
    if numeric_count > 0 and numeric_count == len(labels):
        report["warnings"].append(
            f"All {numeric_count} labels are numeric — codes as numbers. "
            f".0 stripping likely needed."
        )

    report["stats"]["row_count"] = df.height
    report["stats"]["unique_labels"] = len(set(labels))
    return report
