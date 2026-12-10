"""
Pandera schemas — doc §4.1 principle 3.
Table-level contract. Grain models object-level hain, yeh DataFrame-level.
"""

import pandera.polars as pa
import polars as pl


LEDGER_SCHEMA = pa.DataFrameSchema(
    columns={
        "entity": pa.Column(str, pa.Check.str_length(min_value=1)),
        "period": pa.Column(pl.Date),
        "account_code": pa.Column(str, pa.Check.str_length(min_value=1)),
        "amount_minor": pa.Column(pl.Int64),
        "measure_type": pa.Column(str, pa.Check.isin(["flow", "balance"])),
        "source_row": pa.Column(pl.Int64, pa.Check.gt(0)),
    },
    strict=True,
    coerce=True,
)


def validate_ledger(df: pl.DataFrame) -> pl.DataFrame:
    """Validate ya SchemaError raise karo — pipeline isse gate karti hai."""
    return LEDGER_SCHEMA.validate(df)
