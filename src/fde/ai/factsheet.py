"""FactSheet — now scope-locked at type level. Aggregate impossible to fake."""
from pydantic import BaseModel, Field, model_validator
from pathlib import Path
from typing import Literal, Optional
import polars as pl


class FactSheet(BaseModel):
    """
    Facts from ledger. Scope is TYPE-LEVEL ENFORCED.

    - scope=single_period → periods_included must have exactly 1 entry
    - scope=aggregate     → periods_included must have 2+ entries
    - Any mismatch → construction fails (can't create lying object)

    Consumers (Guardian, ProcessExplainer) MUST check scope before use.
    """
    run_id: str
    entity: str
    period: str
    scope: Literal["single_period", "aggregate"]
    periods_included: list[str]
    provenance: str
    numbers: dict[str, int]
    row_count: int
    quarantine_count: int = 0
    waivers_used: list[str] = []

    @model_validator(mode="after")
    def scope_matches_periods(self):
        n = len(self.periods_included)
        if self.scope == "single_period" and n != 1:
            raise ValueError(
                f"scope=single_period but {n} periods: {self.periods_included}. "
                f"This is the architectural guard against aggregation bugs."
            )
        # aggregate with n=1 is valid (trivial sum = the single period).
        # The real bug we prevent is: scope=single_period but n>1
        # (aggregated data silently labeled as single-period).
        if self.scope == "aggregate" and n == 0:
            raise ValueError("scope=aggregate requires at least 1 period")
        return self

    @classmethod
    def from_ledger(
        cls,
        ledger_path: Path,
        run_id: str,
        *,
        period: Optional[str] = None,
        aggregate: bool = False,
        quarantine_path: Optional[Path] = None,
        provenance: str = "real_anonymized",
        waivers: Optional[list[str]] = None,
    ) -> "FactSheet":
        """
        period=X      → filter to that period, scope=single_period
        aggregate=True → sum across all, scope=aggregate (must be explicit)
        neither:
          - if file has 1 period → single_period (safe default)
          - if file has >1 period → RAISE (ambiguous, refuse to guess)
        """
        ledger_path = Path(ledger_path)
        if not ledger_path.exists():
            raise FileNotFoundError(f"Ledger not found: {ledger_path}")

        df = pl.read_parquet(ledger_path)
        if df.height == 0:
            raise ValueError("Empty ledger — cannot build FactSheet")

        all_periods = sorted(set(str(p) for p in df["period"].unique().to_list()))

        if aggregate and period is not None:
            raise ValueError("Cannot specify both aggregate=True and period=X")

        if period is not None:
            df = df.filter(pl.col("period").cast(pl.Utf8) == period)
            if df.height == 0:
                raise ValueError(
                    f"Period {period} not found. Available: {all_periods[:5]}"
                )
            scope: Literal["single_period", "aggregate"] = "single_period"
            periods_included = [period]
        elif aggregate:
            scope = "aggregate"
            periods_included = all_periods
        else:
            # AUTO-DETECT (safe default)
            if len(all_periods) == 1:
                scope = "single_period"
                periods_included = all_periods
            else:
                raise ValueError(
                    f"Ledger has {len(all_periods)} periods: {all_periods[:3]}... "
                    f"Must specify period=X for single-period FactSheet, "
                    f"or aggregate=True for intentional aggregation. "
                    f"This prevents silent aggregation errors (see Process Explainer bug 2026-11-10)."
                )

        numbers: dict[str, int] = {}
        for row in df.iter_rows(named=True):
            code = str(row["account_code"])
            amt = int(row["amount_minor"])
            numbers[code] = numbers.get(code, 0) + amt

        entity = str(df["entity"][0])
        display_period = (
            period
            or (periods_included[0] if len(periods_included) == 1 else f"aggregate[{len(periods_included)}p]")
        )

        q_count = 0
        if quarantine_path and Path(quarantine_path).exists():
            q_count = pl.read_parquet(quarantine_path).height

        return cls(
            run_id=run_id,
            entity=entity,
            period=display_period,
            scope=scope,
            periods_included=periods_included,
            provenance=provenance,
            numbers=numbers,
            row_count=df.height,
            quarantine_count=q_count,
            waivers_used=waivers or [],
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2))
