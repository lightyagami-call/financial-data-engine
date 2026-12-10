from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal, Optional
import polars as pl


CellStatus = Literal["pending", "match", "mismatch", "suspicious", "skipped"]


@dataclass
class GoldenSampleCell:
    source_row: int
    column_name: str
    engine_value: float
    stratum: list[str]
    account_code: Optional[str] = None
    verified_value: Optional[float] = None
    status: CellStatus = "pending"
    notes: str = ""


@dataclass
class GoldenSamplePlan:
    run_id: str
    target_cells: int
    cells: list[GoldenSampleCell] = field(default_factory=list)
    strata_coverage: dict[str, int] = field(default_factory=dict)

    @property
    def cell_count(self): return len(self.cells)

    def by_stratum(self, name): return [c for c in self.cells if name in c.stratum]

    def record_verification(self, source_row, verified_value, status="match", notes=""):
        for c in self.cells:
            if c.source_row == source_row:
                c.verified_value = verified_value
                c.status = status
                c.notes = notes
                return
        raise KeyError(f"source_row {source_row} not in sample")


def build_golden_sample(ledger_df, run_id, target_cells=300,
                        amount_col="amount_minor", account_col="account_code",
                        period_col="period", source_row_col="source_row"):
    if ledger_df.height == 0:
        return GoldenSamplePlan(run_id=run_id, target_cells=0)
    rows = list(ledger_df.iter_rows(named=True))
    amounts = [r[amount_col] for r in rows if r.get(amount_col) is not None]
    non_zero = [a for a in amounts if a != 0]
    p90 = sorted(non_zero)[int(len(non_zero) * 0.9)] if non_zero else 0

    strata = defaultdict(list)
    cell_strata = defaultdict(list)
    for idx, row in enumerate(rows):
        amt = row.get(amount_col)
        if amt is None:
            continue
        tags = []
        tags.append("positive" if amt > 0 else ("negative" if amt < 0 else "zero"))
        if amt != 0 and amt >= p90:
            tags.append("high_magnitude")
        if row.get(account_col) is not None:
            tags.append(f"account:{row[account_col]}")
        if row.get(period_col) is not None:
            tags.append(f"period:{row[period_col]}")
        cell_strata[idx] = tags
        for t in tags:
            strata[t].append(idx)

    picked = {}
    for sname in strata:
        if len(picked) >= target_cells: break
        for idx in strata[sname]:
            if idx not in picked:
                picked[idx] = _make(rows[idx], cell_strata[idx], source_row_col, amount_col, account_col)
                break
    while len(picked) < target_cells:
        progress = False
        for sname in strata:
            if len(picked) >= target_cells: break
            for idx in strata[sname]:
                if idx not in picked:
                    picked[idx] = _make(rows[idx], cell_strata[idx], source_row_col, amount_col, account_col)
                    progress = True
                    break
        if not progress: break

    cells = list(picked.values())
    cov = defaultdict(int)
    for c in cells:
        for s in c.stratum: cov[s] += 1
    return GoldenSamplePlan(run_id=run_id, target_cells=target_cells, cells=cells, strata_coverage=dict(cov))


def _make(row, tags, source_row_col, amount_col, account_col):
    return GoldenSampleCell(
        source_row=int(row[source_row_col]),
        column_name=amount_col,
        engine_value=float(row[amount_col]),
        stratum=list(tags),
        account_code=row.get(account_col),
    )
