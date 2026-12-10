"""TB -> statements. The point of Phase 3: statements DERIVED from the journal must equal statements SUPPLIED.

Conventions (documented, enforced):
  * P&L rows   : monthly activity, natural-positive for the account's normal side.
  * BS rows    : closing balance, natural-positive for the account's normal side.
  * RE_DERIVED : all-time earnings not yet closed to an equity account (so A = L + E holds without closing entries).
  * Contra accounts are treated as contra-ASSET (allowance, accumulated depreciation).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import polars as pl

LEDGER = {"entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
          "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64}
CF_SCHEMA = {"entity": pl.Utf8, "period": pl.Date, "section": pl.Utf8,
             "account_code": pl.Utf8, "amount_minor": pl.Int64}
ASSET_SIDE = ("asset", "contra")


@dataclass
class Derived:
    pnl: pl.DataFrame
    balance_sheet: pl.DataFrame
    cash_flow: pl.DataFrame
    checks: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)
    identity_detail: list = field(default_factory=list)


def _natural(net: int, normal: str) -> int:
    return net if normal == "debit" else -net


def derive_statements(tb: pl.DataFrame, coa) -> Derived:
    info = {e.account_code: e for e in coa}
    pnl, bs, cf, issues = [], [], [], []
    ident_ok, cf_ok, unclassified, excluded = True, True, set(), {}
    periods = sorted(tb["period"].unique().to_list())
    prev_cum: dict[str, int] = {}
    entity = tb["entity"][0] if tb.height else ""
    a_eq: list[dict] = []
    for p in periods:
        rows = tb.filter(pl.col("period") == p).iter_rows(named=True)
        cum, activity = {}, {}
        assets = liab = eq = pl_cum = 0
        ni_net_debit = 0
        for r in rows:
            c = r["account_code"]; e = info.get(c)
            stmt, cls = r["statement"], (e.account_class if e else "other")
            nb = e.normal_balance if e else ("debit" if r["net_minor"] >= 0 else "credit")  # nomutate: for net == 0 both branches give 0
            cum[c] = r["cum_net_minor"]; activity[c] = r["net_minor"]
            if stmt == "income":
                pl_cum += r["cum_net_minor"]
                ni_net_debit += r["net_minor"]
                if r["net_minor"] != 0:
                    pnl.append((entity, p, c, _natural(r["net_minor"], nb), "flow", 0))  # nomutate: source_row placeholder
            else:
                bs.append((entity, p, c, _natural(r["closing_net_minor"], nb), "balance", 0))  # nomutate: source_row placeholder
                if cls in ASSET_SIDE:
                    assets += r["cum_net_minor"]
                else:
                    if cls == "liability": liab += -r["cum_net_minor"]
                    else: eq += -r["cum_net_minor"]
        re_derived = -pl_cum
        if re_derived != 0:
            bs.append((entity, p, "RE_DERIVED", re_derived, "balance", 0))  # nomutate: source_row placeholder
        diff = assets - (liab + eq + re_derived)
        ident_ok &= diff == 0
        a_eq.append({"period": str(p), "assets": assets, "liabilities": liab, "equity": eq + re_derived, "diff": diff})

        # ---- indirect cash flow ----
        sections = {"operating": 0, "investing": 0, "financing": 0}
        net_income = -ni_net_debit
        sections["operating"] += net_income
        cf.append((entity, p, "operating", "NET_INCOME", net_income))
        d_cash = 0
        for c, cn in cum.items():
            e = info.get(c)
            if e is None or e.statement != "balance":
                continue
            delta = cn - prev_cum.get(c, 0)
            cat = e.cash_flow_category
            if cat == "cash":
                d_cash += delta
            else:
                eff = -delta
                if eff == 0:
                    continue
                if cat in sections:
                    sections[cat] += eff
                    cf.append((entity, p, cat, c, eff))
                elif cat == "none":
                    excluded[c] = excluded.get(c, 0) + eff      # surfaced below: excluded movement means CF cannot tie
                else:
                    unclassified.add(c)
                    sections["operating"] += eff           # visible fallback, flagged below
                    cf.append((entity, p, "operating", c + "*", eff))
        total = sum(sections.values())
        cf_ok &= total == d_cash
        prev_cum = {**prev_cum, **cum}
    if excluded:
        issues.append(f"{len(excluded)} account(s) marked cash_flow_category 'none' moved {sum(excluded.values())} minor units "
                      f"— excluded from the cash-flow statement, which therefore cannot tie to the cash movement: {sorted(excluded)[:8]}")
    if unclassified:
        issues.append(f"{len(unclassified)} balance accounts lack cash_flow_category (shown with * in operating): {sorted(unclassified)[:8]}")
    mk = lambda rows, sch: pl.DataFrame(rows, schema=list(sch.items()), orient="row") if rows else pl.DataFrame(schema=sch)
    return Derived(
        pnl=mk(pnl, LEDGER), balance_sheet=mk(bs, LEDGER),
        cash_flow=mk(cf, CF_SCHEMA),
        checks={"assets_eq_liabilities_plus_equity": ident_ok, "cash_flow_ties_to_cash_movement": cf_ok,
                "cash_flow_fully_classified": not unclassified},
        issues=issues, identity_detail=a_eq,
    )


def tie_to_supplied(derived: pl.DataFrame, supplied: pl.DataFrame, tolerance_minor: int = 0) -> dict:
    """Derived-from-TB vs separately supplied statement (Phase 1/2 ledger.parquet). Keyed (period, account)."""
    d = {(r["period"], r["account_code"]): r["amount_minor"] for r in derived.iter_rows(named=True)}
    s = {(r["period"], r["account_code"]): r["amount_minor"] for r in supplied.iter_rows(named=True)}
    keys = set(d) | set(s)
    mism = [(k, d.get(k), s.get(k)) for k in keys
            if k in d and k in s and abs(d[k] - s[k]) > tolerance_minor]
    only_d = [k for k in keys if k in d and k not in s]
    only_s = [k for k in keys if k in s and k not in d]
    return {"compared": len([k for k in keys if k in d and k in s]), "mismatched": len(mism),
            "only_in_derived": len(only_d), "only_in_supplied": len(only_s),
            "tied": not mism and not only_s, "sample": [(str(k[0]), k[1], dv, sv) for k, dv, sv in mism[:10]]}
