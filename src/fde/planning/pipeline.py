"""Budget/plan pipeline (Phase 5): read (wide|long) -> map -> sign policy -> plan lines -> variance vs actuals."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl
from pydantic import ValidationError

from src.fde.accounting.amounts import parse_amount
from src.fde.audit import MappingEvidence, save_recipe
from src.fde.contract import HandoffManifest, ControlTotal, Provenance
from src.fde.core.control_totals import reconcile_totals
from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError, month_end
from src.fde.core.signs import apply_sign_policy
from src.fde.core.tabular import load_table
from src.fde.grains.plan import PlanLine
from src.fde.obs import RunContext
from src.fde.pipeline.gate import Gate, decide_gate, QuarantineRow, write_quarantine
from src.fde.pipeline.mapper import COAMapper, COAEntry
from src.fde.pipeline.output.manifest_writer import write_manifest, hash_file, hash_recipe
from src.fde.planning.variance import compute_variance, summarize

ALIASES = {
    "account": ["account", "account name", "line item", "line", "item", "category", "description", "account code"],
    "scenario": ["scenario", "version", "case"],
    "period": ["month", "period", "date"],
    "amount": ["amount", "budget", "plan", "budget amount", "plan amount", "value"],
}


@dataclass
class PlanConfig:
    entity: str
    data_provenance: Provenance
    scenario: str = "base"
    sign_policy: str = "as_reported"
    unit_scale: int = 1
    currency: str = "USD"
    date_order: Optional[str] = None
    materiality_pct: float = 0.10
    materiality_abs_minor: int = 100_00
    engine_version: str = "0.2.0"
    coa_version: str = "1.0.0"


@dataclass
class PlanResult:
    gate: Gate
    run_id: str
    out_dir: Path
    manifest_path: Path
    plan_df: pl.DataFrame
    variance_df: Optional[pl.DataFrame]
    summary_df: Optional[pl.DataFrame]
    checks: dict
    quarantined: int
    extension: dict = field(default_factory=dict)


def _q(run_id, row, label, reason, note="", method="plan"):
    return QuarantineRow(run_id=run_id, source_row=row, source_label=str(label), method=method,
                         candidates=[{"name": note, "score": 0.0}] if note else [], reason=reason)


def run_plan_pipeline(file_path, run_id: str, config: PlanConfig, coa: list[COAEntry], *,
                      actuals: Optional[pl.DataFrame] = None, approvals: Optional[dict] = None,
                      sign_overrides: Optional[dict] = None, out_dir: Optional[Path] = None,
                      fail_ratio: float = 0.10, approval_date: Optional[date] = None) -> PlanResult:
    file_path = Path(file_path)
    from src.fde.planning.xero_budget import looks_like_budget_variance
    if looks_like_budget_variance(file_path):
        raise ValueError(f"{file_path.name} is a Xero 'Budget Variance' report (actual and budget side by side, ranges like "
                         "'Jan-Nov 2026'), not a plan file. Use src.fde.planning.xero_budget.read_budget_variance(); "
                         "if every budget cell is 0 the company has no budget defined.")
    approvals, sign_overrides = approvals or {}, sign_overrides or {}
    approval_date = approval_date or date.today()
    out_dir = Path(out_dir) if out_dir else Path("outputs") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    trace = RunContext(run_id, out_dir)
    try:
        trace.enter("read")
        tbl = load_table(file_path, ALIASES, ["account"], wide_ok=True, date_order=config.date_order)
        if not tbl.period_cols:                         # long layout
            tbl = load_table(file_path, ALIASES, ["account", "period", "amount"], date_order=config.date_order)
        trace.exit("read", rows_out=len(tbl.rows))
        quarantine: list[QuarantineRow] = []
        classes = {e.account_code: e.account_class for e in coa}

        labels = sorted({str(r["account"]).strip() for r in tbl.rows if r.get("account") not in (None, "")})
        mapper = COAMapper(coa=coa, fuzzy_threshold=0.85)
        res = dict(zip(labels, mapper.match_many(labels)))
        code_of, evidence = {}, []
        for lab, r in res.items():
            if r.method in ("code", "alias", "rule") or (r.method == "fuzzy" and lab in approvals):
                code_of[lab] = r.account_code
                ev = r.to_evidence(approved_by=approvals.get(lab), approved_at=approval_date)
                if ev is not None:
                    evidence.append(ev)

        lines, row_ids_ok = [], set()
        sign_audit = {"kept": 0, "flipped": 0, "conflicts": 0}
        for r in tbl.rows:
            lab = str(r.get("account") or "").strip()
            if not lab:
                quarantine.append(_q(run_id, r["_row"], "", "unresolved", "empty account")); continue
            if lab not in code_of:
                quarantine.append(_q(run_id, r["_row"], lab, "unresolved", "account not in CoA", "mapper")); continue
            code = code_of[lab]
            scenario = str(r.get("scenario") or config.scenario).strip().lower()
            cells = list(r["_periods"].items()) if "_periods" in r else [(None, r.get("amount"))]
            tmp, failed = [], False
            for p, v in cells:
                try:
                    per = month_end(p.year, p.month) if p is not None else (
                        lambda d: month_end(d.year, d.month))(parse_period(r.get("period"), config.date_order))
                    amt = to_minor(parse_amount(v), config.unit_scale, config.currency)
                except (PeriodError, MoneyError, ValueError) as e:
                    quarantine.append(_q(run_id, r["_row"], lab, "bad_date" if isinstance(e, PeriodError) else "data_error", str(e)))
                    failed = True; break
                if amt == 0 and v in (None, ""):
                    continue                              # empty month cell: no plan amount (not a zero plan)
                dec = apply_sign_policy(amt, classes.get(code, "other"), config.sign_policy, sign_overrides.get(lab))
                if dec.action == "conflict":
                    sign_audit["conflicts"] += 1
                    quarantine.append(_q(run_id, r["_row"], lab, "sign_conflict", dec.note, "sign")); failed = True; break
                sign_audit["flipped" if dec.action == "flipped" else "kept"] += 1
                tmp.append({"entity": config.entity, "scenario": scenario, "period": per, "account_code": code,
                            "amount_minor": dec.amount_minor, "source_row": r["_row"]})
            if failed:
                continue                                  # all-or-nothing per source row
            for t in tmp:
                try:
                    PlanLine(**t)                         # contract-first
                except ValidationError as e:
                    quarantine.append(_q(run_id, r["_row"], lab, "data_error", str(e)[:120])); tmp = []; break
            lines.extend(tmp); row_ids_ok.add(r["_row"])

        # ---- control totals from the sheet's Total rows, per period column ----
        ctot = []
        if tbl.totals and tbl.period_cols:
            for t in tbl.totals:
                for per_date in {p for p in t["_periods"]}:
                    try:
                        exp = float(parse_amount(t["_periods"][per_date]))
                    except MoneyError:
                        continue
                    detail = []
                    for r in tbl.rows:
                        if r["_row"] < t["_row"] and "_periods" in r:
                            try:
                                detail.append((r["_row"], float(parse_amount(r["_periods"].get(per_date)))))
                            except MoneyError:
                                pass
                    label = str(t.get("account") or "Total")
                    ct = reconcile_totals(detail, [(t["_row"], f"{label} {per_date}", exp)])
                    ctot.extend(ct)

        plan_df = pl.DataFrame(lines, schema={"entity": pl.Utf8, "scenario": pl.Utf8, "period": pl.Date,
                                              "account_code": pl.Utf8, "amount_minor": pl.Int64, "source_row": pl.Int64})
        # ---- variance ----
        var_df = sum_df = None
        align = {"unbudgeted_accounts": [], "plan_only_accounts": [], "future_periods": 0}
        if actuals is not None and plan_df.height:
            as_of = actuals["period"].max()
            rows = compute_variance(plan_df.to_dicts(), actuals.to_dicts(), classes, as_of,
                                    config.materiality_pct, config.materiality_abs_minor)
            var_df = pl.DataFrame(rows, schema={
                "scenario": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8, "account_class": pl.Utf8,
                "plan_minor": pl.Int64, "actual_minor": pl.Int64, "variance_minor": pl.Int64, "variance_pct": pl.Float64,
                "favorable": pl.Boolean, "material": pl.Boolean, "status": pl.Utf8,
                "plan_missing": pl.Boolean, "actual_missing": pl.Boolean})
            sum_df = pl.DataFrame(summarize(rows)) if rows else None
            closed = var_df.filter(pl.col("status") == "closed")
            align["unbudgeted_accounts"] = sorted(closed.filter(pl.col("plan_missing"))["account_code"].unique().to_list())
            plan_codes = set(plan_df["account_code"].to_list()); act_codes = set(actuals["account_code"].to_list())
            align["plan_only_accounts"] = sorted(plan_codes - act_codes)
            align["future_periods"] = var_df.filter(pl.col("status") == "future")["period"].n_unique()
            # identity: sum of variances == sum(actual) - sum(plan) over closed rows
            ident = int(closed["variance_minor"].sum()) == int(closed["actual_minor"].sum()) - int(closed["plan_minor"].sum())
            # an undeclared sign convention (e.g. expenses shown negative in the budget) makes every variance
            # garbage while the arithmetic identity still holds -> compare plan vs actual sign per class
            dis, tot = {"revenue": 0, "expense": 0}, {"revenue": 0, "expense": 0}
            for rw in closed.iter_rows(named=True):
                c = rw["account_class"]
                if c in tot and rw["plan_minor"] and rw["actual_minor"]:
                    tot[c] += 1
                    dis[c] += (rw["plan_minor"] < 0) != (rw["actual_minor"] < 0)
            sign_ok = all(tot[c] == 0 or dis[c] / tot[c] < 0.5 for c in tot)
        else:
            ident, sign_ok = True, True

        n_rows = len(tbl.rows)
        gate = decide_gate(len({q.source_row for q in quarantine}), max(n_rows, 1), fail_ratio=fail_ratio)
        checks = {
            "no_silent_drops": ({r["_row"] for r in tbl.rows}
                                == row_ids_ok | {q.source_row for q in quarantine}),
            "plan_totals_tie": all(c.passed for c in ctot),
            "variance_identity": ident,
            "sign_consistent_with_actuals": sign_ok,
            "plan_covers_actuals": not align["unbudgeted_accounts"] if actuals is not None else True,
            "plan_accounts_have_actuals": not align["plan_only_accounts"] if actuals is not None else True,
            "has_plan_rows": plan_df.height > 0,
            "scenario_declared": plan_df.height == 0 or plan_df["scenario"].n_unique() >= 1,
        }
        if not checks["has_plan_rows"] or not checks["variance_identity"]:
            gate = Gate.FAIL
        elif gate == Gate.PASS and not all(checks.values()):
            gate = Gate.PASS_WITH_WARNINGS

        paths = {"plan_line": out_dir / "plan_line.parquet"}
        plan_df.write_parquet(paths["plan_line"])
        if var_df is not None:
            paths["variance"] = out_dir / "variance.parquet"; var_df.write_parquet(paths["variance"])
        if sum_df is not None and sum_df.height:
            paths["variance_summary"] = out_dir / "variance_summary.parquet"; sum_df.write_parquet(paths["variance_summary"])
        paths["quarantine"] = write_quarantine(quarantine, out_dir)
        recipe = save_recipe(evidence, out_dir / "recipe.json"); paths["recipe"] = recipe
        ext = {"scenarios": sorted(plan_df["scenario"].unique().to_list()) if plan_df.height else [],
               "layout": tbl.meta["layout"], "sign_policy": config.sign_policy, "sign_audit": sign_audit,
               "alignment": align, "sheet_total_checks": len(ctot)}
        pr = (plan_df["period"].min(), plan_df["period"].max()) if plan_df.height else (date.today(), date.today())
        manifest = HandoffManifest(
            run_id=run_id, engine_version=config.engine_version, coa_version=config.coa_version,
            recipe_hash=hash_recipe(recipe), input_hash=hash_file(file_path), source_type="plan", grain="plan_line",
            period_range=pr, period_basis="per_row", sign_policy=config.sign_policy, unit_scale=config.unit_scale,
            currency=config.currency, row_counts={"detail": plan_df.height, "quarantined": len(quarantine), "raw": n_rows},
            control_totals=ctot, checks_passed=checks, paths={k: str(v) for k, v in paths.items()},
            data_provenance=config.data_provenance, entity=config.entity, gate=gate.value, extensions={"plan": json.loads(json.dumps(ext, default=str))})
        mpath = write_manifest(manifest, out_dir)
        trace.close(gate=gate.value)
        return PlanResult(gate, run_id, out_dir, mpath, plan_df, var_df, sum_df, checks, len(quarantine), ext)
    except Exception as e:
        try:
            trace.fail(e); trace.close(gate="FAIL")
        except Exception:
            pass
        raise
