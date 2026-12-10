"""Package gate — the last line of defence before a downstream engine (forecast / unit economics) reads anything.

Per-source gates say "this file is clean". The package gate says "these sources, together, describe ONE company
consistently". It re-derives cross-source reconciliations from the written artifacts (not from in-memory state), so it
verifies what the downstream engine will actually read, and it hashes every artifact so tampering is detectable later.

    package.json  = verdict + per-source summary + cross-checks + artifact index (sha256)
    verify_package(path) re-hashes the index and reports any drift.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl

from src.fde.contract import CONTRACT_VERSION
from src.fde.core.atomic import atomic_write_text
from src.fde.pipeline.gate import Gate
from src.fde.pipeline.output.manifest_writer import read_manifest
from src.fde.saas.mrr import recon_mrr_revenue
from src.fde.billing.deferred import recon_to_gl


@dataclass
class PackageResult:
    gate: Gate
    entity: Optional[str]
    period_range: tuple
    sources: list = field(default_factory=list)
    cross_checks: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    provenance_label: str = ""
    package_path: Optional[Path] = None


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""):
            h.update(ch)
    return h.hexdigest()


def _check(name, ok, detail="", severity="warn"):
    return {"name": name, "passed": bool(ok), "detail": detail, "severity": severity}


def build_package(run_dirs: list, out_dir, *, revenue_code: str = "4010",
                  codes: Optional[dict] = None, mrr_tolerance_pct: float = 0.0) -> PackageResult:
    codes = codes or {"ar": "1100", "deferred": "2100", "revenue": "4010", "tax": "2200"}
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    runs = {}
    for d in run_dirs:
        d = Path(d); m = read_manifest(d / "manifest.json")
        if m.source_type in runs:
            raise ValueError(f"two runs of source_type '{m.source_type}' in one package: {d}")
        runs[m.source_type] = (d, m)
    issues, checks, sources = [], [], []

    # ---- 1. per-source gates + provenance + contract ----
    entities = {m.entity for _, m in runs.values() if m.entity}
    checks.append(_check("single_entity", len(entities) <= 1, f"entities={sorted(entities)}", "fail"))
    for st, (d, m) in sorted(runs.items()):
        sources.append({"source_type": st, "run_id": m.run_id, "gate": m.gate, "provenance": m.data_provenance,
                        "period_range": [str(m.period_range[0]), str(m.period_range[1])],
                        "contract_version": m.contract_version, "input_hash": m.input_hash,
                        "checks_failed": sorted(k for k, v in m.checks_passed.items() if not v)})
        checks.append(_check(f"gate:{st}", m.gate != "FAIL", f"{m.gate}", "fail"))
        checks.append(_check(f"all_checks_passed:{st}", all(m.checks_passed.values()),
                             ",".join(sorted(k for k, v in m.checks_passed.items() if not v)) or "ok"))
    provs = {m.data_provenance for _, m in runs.values()}
    prov_label = next(iter(provs)) if len(provs) == 1 else "mixed(" + "+".join(sorted(provs)) + ")"
    if "synthetic" in provs and len(provs) > 1:
        issues.append("package mixes synthetic and real sources: never quote a single combined accuracy claim")

    # ---- 2. period overlap ----
    lo = max(m.period_range[0] for _, m in runs.values()); hi = min(m.period_range[1] for _, m in runs.values())
    checks.append(_check("sources_share_periods", lo <= hi, f"overlap {lo}..{hi}", "fail"))

    # ---- 3. cross-source reconciliations, re-derived from artifacts ----
    tb = None
    if "tb" in runs:
        tb = pl.read_parquet(runs["tb"][0] / "trial_balance.parquet")
        gl_ext = runs["tb"][1].extensions.get("gl", {})
        checks.append(_check("gl_identity_A_eq_L_plus_E", runs["tb"][1].checks_passed.get("assets_eq_liabilities_plus_equity", False),
                             "balance identity (never waivable)", "fail"))
    if tb is not None and "mrr" in runs:
        wf = pl.read_parquet(runs["mrr"][0] / "mrr_waterfall.parquet")
        mrr = {r["period"]: r["closing_mrr"] for r in wf.iter_rows(named=True)}
        rev = {r["period"]: -r["net_minor"] for r in tb.filter(pl.col("account_code") == revenue_code).iter_rows(named=True)}
        adj = {}
        if "invoice" in runs:
            inv = pl.read_parquet(runs["invoice"][0] / "invoice_line.parquet").filter(pl.col("doc_type") == "credit_note")
            for r in inv.iter_rows(named=True):
                p = date(r["issue_date"].year, r["issue_date"].month, 1)
                from src.fde.core.periods import month_end
                pe = month_end(r["issue_date"].year, r["issue_date"].month)
                adj[pe] = adj.get(pe, 0) + r["amount_minor"]
        common = sorted(set(mrr) & set(rev))
        rec = recon_mrr_revenue({p: mrr[p] for p in common}, {p: rev[p] for p in common}, adj, mrr_tolerance_pct)
        bad = [r for r in rec if not r["within_tolerance"]]
        checks.append(_check("mrr_reconciles_to_gl_subscription_revenue", not bad,
                             f"{len(rec)} periods, {len(bad)} outside tolerance; max unexplained "
                             f"{max((abs(r['unexplained_minor']) for r in rec), default=0)} minor"))
    if tb is not None and "invoice" in runs:
        d = runs["invoice"][0]
        rf = pl.read_parquet(d / "ar_rollforward.parquet").to_dicts()
        de = pl.read_parquet(d / "deferred_revenue.parquet").to_dicts()
        inv = pl.read_parquet(d / "invoice_line.parquet")
        from src.fde.core.periods import month_end
        tax = defaultdict(int)
        for r in inv.iter_rows(named=True):
            tax[month_end(r["issue_date"].year, r["issue_date"].month)] += r["tax_minor"] if r["doc_type"] == "invoice" else -r["tax_minor"]
        periods = [r["period"] for r in rf if r["period"] in set(tb["period"].to_list())]
        rows = recon_to_gl(periods, [r for r in rf if r["period"] in periods], [r for r in de if r["period"] in periods], tax, tb, codes)
        for item in ("ar", "deferred_revenue", "revenue", "sales_tax"):
            sub = [r for r in rows if r["item"] == item]
            checks.append(_check(f"invoices_reconcile_to_gl:{item}", all(r["ties"] for r in sub),
                                 f"{sum(1 for r in sub if not r['ties'])} of {len(sub)} periods differ"))
    if "plan" in runs and tb is not None:
        pm = runs["plan"][1]
        checks.append(_check("plan_aligned_to_actuals", pm.checks_passed.get("plan_covers_actuals", True)
                             and pm.checks_passed.get("sign_consistent_with_actuals", True), "see plan run"))
    if "mrr" in runs and "invoice" in runs:
        m_keys = set(pl.read_parquet(runs["mrr"][0] / "customer_period.parquet")["customer_key"].to_list())
        i_keys = set(pl.read_parquet(runs["invoice"][0] / "invoice_line.parquet")["customer_key"].to_list())
        checks.append(_check("invoiced_customers_exist_in_mrr", i_keys <= m_keys, f"{len(i_keys - m_keys)} invoiced customers without MRR"))

    # ---- verdict ----
    hard_fail = [c for c in checks if not c["passed"] and c["severity"] == "fail"]
    warn = [c for c in checks if not c["passed"] and c["severity"] == "warn"]
    gate = Gate.FAIL if hard_fail else (Gate.PASS_WITH_WARNINGS if (warn or issues) else Gate.PASS)

    # ---- artifact index with hashes ----
    index = {}
    for st, (d, m) in runs.items():
        for k, v in m.paths.items():
            p = Path(v)
            p = p if p.exists() else d / p.name
            if p.exists():
                index[f"{st}/{k}"] = {"path": str(p), "sha256": _sha(p)}
        index[f"{st}/manifest"] = {"path": str(d / "manifest.json"), "sha256": _sha(d / "manifest.json")}
    pr = (str(lo), str(hi))
    doc = {"contract_version": CONTRACT_VERSION, "gate": gate.value, "entity": next(iter(entities), None),
           "overlap_period_range": list(pr), "provenance": prov_label, "sources": sources, "cross_checks": checks,
           "issues": issues, "artifacts": index}
    path = atomic_write_text(out_dir / "package.json", json.dumps(doc, indent=2, sort_keys=True))
    atomic_write_text(out_dir / "PACKAGE_REPORT.md", render_report(doc))
    return PackageResult(gate, next(iter(entities), None), (lo, hi), sources, checks, issues, prov_label, path)


def verify_package(package_json) -> dict:
    """Re-hash every artifact the package points at. Any drift == the downstream engine must refuse to read."""
    doc = json.loads(Path(package_json).read_text())
    drift, missing = [], []
    for name, a in doc["artifacts"].items():
        p = Path(a["path"])
        if not p.exists():
            missing.append(name); continue
        if _sha(p) != a["sha256"]:
            drift.append(name)
    return {"ok": not drift and not missing, "drift": drift, "missing": missing, "checked": len(doc["artifacts"])}


def render_report(doc: dict) -> str:
    L = [f"# Package report — {doc['entity']}", "", f"**Gate: {doc['gate']}**  ·  provenance: `{doc['provenance']}`  ·  "
         f"overlap: {doc['overlap_period_range'][0]} → {doc['overlap_period_range'][1]}", "",
         "## Sources", "", "| source | run | gate | provenance | checks failed |", "|---|---|---|---|---|"]
    for s in doc["sources"]:
        L.append(f"| {s['source_type']} | {s['run_id']} | {s['gate']} | {s['provenance']} | {', '.join(s['checks_failed']) or '—'} |")
    L += ["", "## Cross-source checks", "", "| check | result | detail |", "|---|---|---|"]
    for c in doc["cross_checks"]:
        L.append(f"| {c['name']} | {'PASS' if c['passed'] else ('FAIL' if c['severity']=='fail' else 'WARN')} | {c['detail']} |")
    if doc["issues"]:
        L += ["", "## Issues", ""] + [f"- {i}" for i in doc["issues"]]
    return "\n".join(L) + "\n"
