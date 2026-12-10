"""MRR pipeline (Phase 4): read -> identity -> panel -> movements -> waterfall -> KPIs -> gate.

Input kinds:
  monthly_mrr    long   Customer | Month | MRR
  wide_mrr       wide   Customer | Jan-25 | Feb-25 | ...   (Total row is reconciled, not dropped)
  subscriptions  long   Customer | Price | Interval | Start | End/Canceled
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl
from pydantic import ValidationError

from src.fde.contract import HandoffManifest, ControlTotal, Provenance
from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError, month_end
from src.fde.core.tabular import load_table
from src.fde.accounting.amounts import parse_amount
from src.fde.grains.customer_period import CustomerPeriod
from src.fde.obs import RunContext
from src.fde.pipeline.gate import Gate, decide_gate, QuarantineRow, write_quarantine
from src.fde.pipeline.output.manifest_writer import write_manifest, hash_file
from src.fde.saas.identity import resolve_names
from src.fde.saas.mrr import (expand_subscription, movements, waterfall, verify_waterfall, kpis,
                              months_between)

ALIASES = {
    "customer": ["customer", "customer id", "customer name", "client", "client name", "account", "account name", "company", "subscriber", "name"],
    "period": ["month", "period", "date", "mrr month", "billing month"],
    "mrr": ["mrr", "monthly recurring revenue", "amount", "monthly amount", "recurring revenue", "mrr (usd)"],
    "price": ["price", "plan price", "plan amount", "subscription amount", "amount per period", "unit amount"],
    "interval": ["interval", "billing interval", "billing period", "billing cycle", "frequency", "period type"],
    "start": ["start", "start date", "subscription start", "started", "created", "begin date"],
    "end": ["end", "end date", "canceled at", "cancelled at", "cancel date", "canceled", "ended at", "termination date"],
}


@dataclass
class MRRConfig:
    entity: str
    data_provenance: Provenance
    input_kind: str = "monthly_mrr"
    currency: str = "USD"
    unit_scale: int = 1
    date_order: Optional[str] = None
    horizon: Optional[date] = None            # last month to evaluate for subscriptions
    engine_version: str = "0.2.0"
    coa_version: str = "n/a"


@dataclass
class MRRResult:
    gate: Gate
    run_id: str
    out_dir: Path
    manifest_path: Path
    panel: dict
    customer_period: pl.DataFrame
    waterfall_df: pl.DataFrame
    kpi_df: pl.DataFrame
    identity_rows: list
    review_queue: list
    checks: dict
    quarantined: int
    extension: dict = field(default_factory=dict)


def _q(run_id, row, label, reason, note="", method="saas"):
    return QuarantineRow(run_id=run_id, source_row=row, source_label=str(label), method=method,
                         candidates=[{"name": note, "score": 0.0}] if note else [], reason=reason)


def run_mrr_pipeline(file_path, run_id: str, config: MRRConfig, *, approved_merges=None, approved_distinct=None,
                     out_dir: Optional[Path] = None, fail_ratio: float = 0.10) -> MRRResult:
    file_path = Path(file_path)
    out_dir = Path(out_dir) if out_dir else Path("outputs") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    trace = RunContext(run_id, out_dir)
    try:
        kind = config.input_kind
        trace.enter("read")
        req = {"monthly_mrr": ["customer", "period", "mrr"], "wide_mrr": ["customer"],
               "subscriptions": ["customer", "price", "interval", "start"]}[kind]
        tbl = load_table(file_path, ALIASES, req, wide_ok=(kind == "wide_mrr"), date_order=config.date_order)
        trace.exit("read", rows_out=len(tbl.rows))

        quarantine: list[QuarantineRow] = []
        recs: list[tuple] = []                 # (row, name, period, mrr_minor)  OR subscription tuples
        subs: list[tuple] = []
        src_row_of: dict = {}
        for r in tbl.rows:
            name = r.get("customer")
            if name is None or not str(name).strip():
                quarantine.append(_q(run_id, r["_row"], "", "unresolved_customer", "empty customer name")); continue
            try:
                if kind == "monthly_mrr":
                    p = month_end(*(lambda d: (d.year, d.month))(parse_period(r["period"], config.date_order)))
                    m = to_minor(parse_amount(r["mrr"]), config.unit_scale, config.currency)
                    if m < 0:
                        raise MoneyError("negative MRR")
                    recs.append((r["_row"], str(name).strip(), p, m))
                elif kind == "wide_mrr":
                    tmp = []
                    for p, v in r["_periods"].items():
                        m = to_minor(parse_amount(v), config.unit_scale, config.currency)
                        if m < 0:
                            raise MoneyError(f"negative MRR in {p}")
                        tmp.append((r["_row"], str(name).strip(), month_end(p.year, p.month), m))
                    recs.extend(tmp)                 # all-or-nothing per row: no half-read customers
                else:
                    price = to_minor(parse_amount(r["price"]), config.unit_scale, config.currency)
                    start = parse_period(r["start"], config.date_order)
                    end = parse_period(r["end"], config.date_order) if r.get("end") not in (None, "") else None
                    subs.append((r["_row"], str(name).strip(), price, str(r["interval"]).strip(), start, end))
            except (MoneyError, PeriodError, ValueError) as e:
                quarantine.append(_q(run_id, r["_row"], name, "bad_date" if isinstance(e, PeriodError) else "data_error", str(e)))

        # ---- identity ----
        trace.enter("identity")
        names = [x[1] for x in (recs or subs)]
        idr = resolve_names(names, approved_merges, approved_distinct)
        trace.exit("identity", rows_out=len(idr.mapping))

        # ---- panel ----
        panel: dict[str, dict[date, int]] = {}
        multi = 0
        if kind == "subscriptions":
            horizon = config.horizon or max([s[4] for s in subs] + [s[5] for s in subs if s[5]] or [date.today()])
            horizon = month_end(horizon.year, horizon.month)
            for row, name, price, interval, start, end in subs:
                try:
                    exp = expand_subscription(price, interval, start, end, horizon)
                except ValueError as e:
                    quarantine.append(_q(run_id, row, name, "data_error", str(e))); continue
                key = idr.mapping[name]; s = panel.setdefault(key, {})
                for p, v in exp.items():
                    s[p] = s.get(p, 0) + v
                src_row_of[(key, None)] = row
        else:
            for row, name, p, m in recs:
                key = idr.mapping[name]; s = panel.setdefault(key, {})
                if p in s:
                    multi += 1
                s[p] = s.get(p, 0) + m
                src_row_of[(key, p)] = row
        if not panel:
            raise ValueError("No usable MRR rows")
        lo = min(p for s in panel.values() for p in s); hi = max(p for s in panel.values() for p in s)
        if config.horizon:
            hi = max(hi, month_end(config.horizon.year, config.horizon.month))
        periods = months_between(lo, hi)

        # ---- movements / waterfall / KPIs ----
        mv = movements(panel, periods)
        wf = waterfall(mv, periods)
        vw = verify_waterfall(wf, panel)
        kp = kpis(wf)
        cp_rows, bad_rows = [], 0
        for r in mv:
            row_no = src_row_of.get((r["customer_key"], r["period"])) or src_row_of.get((r["customer_key"], None)) or 1
            try:
                CustomerPeriod(entity=config.entity, customer_key=r["customer_key"], period=r["period"],
                               mrr_minor=r["mrr_minor"], movement=r["movement"], source_row=row_no)   # contract-first
            except ValidationError:
                bad_rows += 1; continue
            cp_rows.append({"entity": config.entity, **r, "source_row": row_no})

        # ---- control totals from the sheet's own Total row(s) (wide layout) ----
        ctot = []
        if kind == "wide_mrr" and tbl.totals:
            for t in tbl.totals:
                for p, v in t["_periods"].items():
                    try:
                        exp_minor = to_minor(parse_amount(v), config.unit_scale, config.currency)
                    except MoneyError:
                        continue
                    pe = month_end(p.year, p.month)
                    act = sum(s.get(pe, 0) for s in panel.values())
                    ctot.append(ControlTotal(name=f"sheet total {pe}", expected=float(exp_minor), actual=float(act),
                                             passed=exp_minor == act))

        n_in = len(tbl.rows)
        gate = decide_gate(len(quarantine), max(n_in, 1), fail_ratio=fail_ratio)
        checks = {
            "waterfall_closes": vw["closes"],
            "customer_period_contract_valid": bad_rows == 0,
            "identity_review_queue_empty": not idr.review_queue,
            "sheet_totals_tie": all(c.passed for c in ctot),
            "no_silent_drops": (tbl.meta["data_rows"] + tbl.meta["total_rows"] + tbl.meta["blank_rows"] == tbl.meta["body_rows"]
                                and {r["_row"] for r in tbl.rows}
                                == {x[0] for x in recs} | {x[0] for x in subs} | {q.source_row for q in quarantine}),
            "ledger_has_rows": bool(cp_rows),
        }
        if not (checks["waterfall_closes"] and checks["ledger_has_rows"]):
            gate = Gate.FAIL
        elif gate == Gate.PASS and not all(checks.values()):
            gate = Gate.PASS_WITH_WARNINGS

        # ---- write ----
        cp_df = pl.DataFrame(cp_rows, schema={"entity": pl.Utf8, "customer_key": pl.Utf8, "period": pl.Date,
                                              "mrr_minor": pl.Int64, "prev_mrr_minor": pl.Int64, "delta_minor": pl.Int64,
                                              "movement": pl.Utf8, "source_row": pl.Int64})
        wf_df = pl.DataFrame(wf); kp_df = pl.DataFrame(kp)
        paths = {"customer_period": out_dir / "customer_period.parquet", "waterfall": out_dir / "mrr_waterfall.parquet",
                 "kpis": out_dir / "kpis.parquet", "identity_map": out_dir / "identity_map.parquet"}
        cp_df.write_parquet(paths["customer_period"]); wf_df.write_parquet(paths["waterfall"]); kp_df.write_parquet(paths["kpis"])
        pl.DataFrame(idr.rows, schema={"source_name": pl.Utf8, "canonical": pl.Utf8, "customer_key": pl.Utf8,
                                       "method": pl.Utf8}).write_parquet(paths["identity_map"])
        paths["review_queue"] = out_dir / "identity_review_queue.json"
        paths["review_queue"].write_text(json.dumps(idr.review_queue, indent=2))
        paths["quarantine"] = write_quarantine(quarantine, out_dir)
        ext = {"input_kind": kind, "customers": len(panel), "periods": len(periods),
               "identity_review_queue": len(idr.review_queue), "multi_row_customer_periods": multi,
               "waterfall": vw, "layout": tbl.meta["layout"], "total_rows_reconciled": len(ctot)}
        manifest = HandoffManifest(
            run_id=run_id, engine_version=config.engine_version, coa_version=config.coa_version,
            recipe_hash=hashlib.sha256(json.dumps(idr.rows, sort_keys=True).encode()).hexdigest(), input_hash=hash_file(file_path), source_type="mrr", grain="customer_period",
            period_range=(periods[0], periods[-1]), period_basis="per_row", unit_scale=config.unit_scale,
            currency=config.currency, row_counts={"detail": len(cp_rows), "quarantined": len(quarantine), "raw": n_in},
            control_totals=ctot, checks_passed=checks, paths={k: str(v) for k, v in paths.items()},
            data_provenance=config.data_provenance, entity=config.entity, gate=gate.value, extensions={"mrr": json.loads(json.dumps(ext, default=str))},
        )
        mpath = write_manifest(manifest, out_dir)
        trace.close(gate=gate.value)
        return MRRResult(gate, run_id, out_dir, mpath, panel, cp_df, wf_df, kp_df, idr.rows, idr.review_queue,
                         checks, len(quarantine), ext)
    except Exception as e:
        try:
            trace.fail(e); trace.close(gate="FAIL")
        except Exception:
            pass
        raise
