"""Trial balance + hierarchy. Period logic, carry-forward and fiscal-year close in one place."""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date

import polars as pl

from src.fde.core.periods import month_end

TB_SCHEMA = {
    "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8, "statement": pl.Utf8,
    "debit_minor": pl.Int64, "credit_minor": pl.Int64, "net_minor": pl.Int64,
    "opening_net_minor": pl.Int64, "closing_net_minor": pl.Int64, "cum_net_minor": pl.Int64,
}


def _next_month_end(d: date) -> date:
    y, m = (d.year, d.month + 1) if d.month < 12 else (d.year + 1, 1)
    return month_end(y, m)


def journal_frame(lines: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(
        [{k: l[k] for k in ("entity", "entry_id", "posting_date", "account_code",
                            "debit_minor", "credit_minor", "source_row")} for l in lines],
        schema={"entity": pl.Utf8, "entry_id": pl.Utf8, "posting_date": pl.Date, "account_code": pl.Utf8,
                "debit_minor": pl.Int64, "credit_minor": pl.Int64, "source_row": pl.Int64},
    )


def build_trial_balance(lines: list[dict], statement_of: dict[str, str], fiscal_year_start_month: int = 1) -> pl.DataFrame:
    """Monthly TB with dense carry-forward.

    closing_net_minor : balance-sheet accounts -> cumulative; P&L accounts -> fiscal-YTD (resets at FY start)
    cum_net_minor     : all-time cumulative for every account (used for the accounting identity)
    net = debits - credits (debit-positive).  Sum of cum_net over ALL accounts is 0 iff books balance.
    """
    if not lines:
        return pl.DataFrame(schema=TB_SCHEMA)
    entity = lines[0]["entity"]
    act: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for l in lines:
        p = month_end(l["posting_date"].year, l["posting_date"].month)
        a = act[(p, l["account_code"])]
        a[0] += l["debit_minor"]; a[1] += l["credit_minor"]
    periods = sorted({p for p, _ in act})
    cur, end, dense = periods[0], periods[-1], []
    while cur <= end:
        dense.append(cur); cur = _next_month_end(cur)
    first_seen: dict[str, date] = {}
    for p, a in sorted(act):
        first_seen.setdefault(a, p)
    out, cum, closing = [], defaultdict(int), defaultdict(int)
    accounts = sorted(first_seen)
    for p in dense:
        fy_start = p.month == fiscal_year_start_month
        for a in accounts:
            if p < first_seen[a]:
                continue
            dr, cr = act.get((p, a), [0, 0])
            net = dr - cr
            stmt = statement_of.get(a, "balance")
            opening = closing[a]
            if stmt == "income" and fy_start:
                opening = 0                                  # P&L resets at fiscal-year start
            closing[a] = opening + net
            cum[a] += net
            out.append({"entity": entity, "period": p, "account_code": a, "statement": stmt,
                        "debit_minor": dr, "credit_minor": cr, "net_minor": net,
                        "opening_net_minor": opening, "closing_net_minor": closing[a], "cum_net_minor": cum[a]})
    return pl.DataFrame(out, schema=TB_SCHEMA)


def tb_balance_check(tb: pl.DataFrame) -> dict:
    """total debits == total credits, and every period's cumulative net sums to zero."""
    if tb.height == 0:
        return {"debits": 0, "credits": 0, "balanced": False, "bad_periods": []}
    dr, cr = int(tb["debit_minor"].sum()), int(tb["credit_minor"].sum())
    per = tb.group_by("period").agg(pl.col("cum_net_minor").sum().alias("s")).sort("period")
    bad = [str(r["period"]) for r in per.iter_rows(named=True) if r["s"] != 0]
    return {"debits": dr, "credits": cr, "balanced": dr == cr and not bad, "bad_periods": bad}


# ---------------- hierarchy ----------------
def validate_hierarchy(coa) -> list[str]:
    """Orphan parents, self-parent, cycles. Returns human-readable issues ([] == valid)."""
    parent = {e.account_code: getattr(e, "parent_code", None) for e in coa}
    issues = []
    for c, p in parent.items():
        if p is not None and p not in parent:
            issues.append(f"{c}: parent {p} not in CoA")
        if p == c:
            issues.append(f"{c}: is its own parent")
    for c in parent:
        seen, cur = set(), c
        while cur is not None and cur in parent:
            if cur in seen:
                issues.append(f"cycle through {c}"); break
            seen.add(cur); cur = parent[cur]
    return sorted(set(issues))


def rollup(tb: pl.DataFrame, coa) -> pl.DataFrame:
    """Add parent rows (is_rollup=True) whose amounts are the sum of all descendants, per period."""
    children = defaultdict(list)
    for e in coa:
        if getattr(e, "parent_code", None):
            children[e.parent_code].append(e.account_code)
    def descendants(c):
        out = []
        for ch in children.get(c, []):
            out.append(ch); out.extend(descendants(ch))
        return out
    base = tb.with_columns(pl.lit(False).alias("is_rollup"))
    extra = []
    for parent_code in children:
        d = descendants(parent_code)
        sub = tb.filter(pl.col("account_code").is_in(d))
        if sub.height == 0:
            continue
        agg = sub.group_by(["entity", "period"]).agg(
            pl.col("debit_minor").sum(), pl.col("credit_minor").sum(), pl.col("net_minor").sum(),
            pl.col("opening_net_minor").sum(), pl.col("closing_net_minor").sum(), pl.col("cum_net_minor").sum(),
        ).with_columns(pl.lit(parent_code).alias("account_code"),
                       pl.lit(sub["statement"][0]).alias("statement"), pl.lit(True).alias("is_rollup"))
        extra.append(agg.select(base.columns))
    return pl.concat([base] + extra) if extra else base
