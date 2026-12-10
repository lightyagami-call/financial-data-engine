"""Stage-boundary invariants — fail loud, never silent."""


class InvariantError(Exception):
    """Pipeline HALTED — invariant violated."""


def check_reader_invariant(meta: dict, df_rows: int) -> None:
    """Reader must account for every source row."""
    title = len(meta.get("title_rows", []))
    total = len(meta.get("total_rows", []))
    blank = len(meta.get("blank_rows", []))
    header = 1 if meta.get("header_row", -1) >= 0 else 0
    raw = meta.get("raw_row_count", 0)

    accounted = df_rows + title + total + blank + header
    if raw > 0 and accounted != raw:
        raise InvariantError(
            f"Reader dropped rows: raw={raw}, accounted={accounted} "
            f"(df={df_rows} + title={title} + total={total} + blank={blank} + header={header}). "
            f"Missing {raw - accounted} rows silently."
        )


def check_mapper_integrity(
    iteration_labels: list[str],
    resolved_keys: set[str],
    label_column: str,
) -> None:
    """
    THE critical invariant (would have caught bug #8 in 1 round).

    Every resolved key MUST be in the iteration label set.
    If resolved has '703' but iteration has '703.0' → mismatch → 47 rows falsely quarantined.
    """
    iterated = set(str(v).strip() for v in iteration_labels if v is not None)
    orphan = resolved_keys - iterated
    if orphan:
        sample = list(orphan)[:3]
        iter_sample = list(iterated)[:3]
        raise InvariantError(
            f"MAPPER KEY MISMATCH: {len(orphan)} resolved labels not in iteration set. "
            f"Resolved examples: {sample}. Iteration examples: {iter_sample}. "
            f"Root cause: mapper strips/normalizes labels but pipeline keys by original. "
            f"FIX: resolved_label_to_code must use the SAME key form as {label_column}."
        )


def check_output_invariant(
    input_rows: int,
    ledger_rows: int,
    quarantine_rows: int,
) -> None:
    """Nothing silently disappears between input and output."""
    accounted = ledger_rows + quarantine_rows
    if accounted != input_rows:
        raise InvariantError(
            f"OUTPUT MISMATCH: {input_rows} input, {accounted} accounted "
            f"(ledger={ledger_rows} + quarantine={quarantine_rows}). "
            f"Missing {input_rows - accounted} rows silently dropped."
        )


def check_ale_invariant(
    ledger_df,
    section_map: dict = None,
    tolerance_pct: float = 0.02,
) -> None:
    """
    A = L + E check. section_map REQUIRED - {account_code: 'asset'|'liability'|'equity'}.
    Do NOT infer from code prefix - 3xx could be liability OR equity.
    """
    import polars as pl

    if ledger_df.height == 0:
        return

    if not section_map:
        raise InvariantError(
            "check_ale_invariant: section_map required. "
            "Pass {account_code: 'asset'|'liability'|'equity'}."
        )

    df = ledger_df.with_columns(
        pl.col("account_code").replace_strict(section_map, default="unknown").alias("section")
    )

    unknown = df.filter(pl.col("section") == "unknown")
    if unknown.height > 0:
        missing = unknown["account_code"].unique().to_list()[:5]
        raise InvariantError(
            f"A=L+E: {unknown.height} rows have unknown section. "
            f"Codes not in section_map: {missing}"
        )

    row = df.select([
        pl.when(pl.col("section") == "asset")
          .then(pl.col("amount_minor")).otherwise(0).sum().alias("a"),
        pl.when(pl.col("section") == "liability")
          .then(pl.col("amount_minor")).otherwise(0).sum().alias("l"),
        pl.when(pl.col("section") == "equity")
          .then(pl.col("amount_minor")).otherwise(0).sum().alias("e"),
    ]).row(0, named=True)

    a = row["a"] / 100.0
    l = row["l"] / 100.0
    e = row["e"] / 100.0
    le = l + e
    diff = abs(a - le)
    pct = diff / max(abs(a), 1.0)

    if pct > tolerance_pct:
        raise InvariantError(
            f"A = L + E FAILED: A={a:,.0f}, L={l:,.0f}, E={e:,.0f}, "
            f"L+E={le:,.0f}, diff={diff:,.0f} ({pct:.2%} off)"
        )


