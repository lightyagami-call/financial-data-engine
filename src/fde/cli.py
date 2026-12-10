"""fde — one command per pipeline, plus `demo` (whole system on a synthetic startup) and `verify`.

Exit codes:  0 = PASS | PASS_WITH_WARNINGS,  1 = PASS_WITH_WARNINGS and --strict,  2 = FAIL / error.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path


def _coa(path):
    from src.fde.config.coa import load_coa
    c = load_coa(path)
    return c, c.to_entries()


def _code(gate, strict=False) -> int:
    g = getattr(gate, "value", gate)
    return 2 if g == "FAIL" else (1 if (strict and g == "PASS_WITH_WARNINGS") else 0)


def _print_checks(name, gate, checks, extra=""):
    bad = sorted(k for k, v in checks.items() if not v)
    print(f"[{getattr(gate, 'value', gate):>18}] {name:<10} {extra}" + (f"  attention: {', '.join(bad)}" if bad else "  all checks passed"))


def cmd_gl(a):
    from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
    c, coa = _coa(a.coa)
    r = run_gl_pipeline(a.file, a.run_id, GLConfig(entity=a.entity, data_provenance=a.provenance, date_order=a.date_order,
                        unit_scale=a.unit_scale, currency=a.currency, coa_version=c.version), coa, out_dir=a.out)
    _print_checks("gl", r.gate, r.checks, f"{r.journal_df.height} lines, {r.quarantined_entries} entries quarantined")
    return _code(r.gate, a.strict)


def cmd_mrr(a):
    from src.fde.saas.pipeline import run_mrr_pipeline, MRRConfig
    r = run_mrr_pipeline(a.file, a.run_id, MRRConfig(entity=a.entity, data_provenance=a.provenance, input_kind=a.kind,
                         date_order=a.date_order, unit_scale=a.unit_scale, currency=a.currency), out_dir=a.out)
    _print_checks("mrr", r.gate, r.checks, f"{r.extension['customers']} customers")
    return _code(r.gate, a.strict)


def cmd_plan(a):
    import polars as pl
    from src.fde.planning.pipeline import run_plan_pipeline, PlanConfig
    c, coa = _coa(a.coa)
    act = pl.read_parquet(a.actuals) if a.actuals else None
    r = run_plan_pipeline(a.file, a.run_id, PlanConfig(entity=a.entity, data_provenance=a.provenance, sign_policy=a.sign_policy,
                          date_order=a.date_order, unit_scale=a.unit_scale, currency=a.currency, coa_version=c.version),
                          coa, actuals=act, out_dir=a.out)
    _print_checks("plan", r.gate, r.checks, f"{r.plan_df.height} plan lines")
    return _code(r.gate, a.strict)


def cmd_invoices(a):
    import polars as pl
    from src.fde.billing.pipeline import run_invoice_pipeline, InvoiceConfig
    tb = pl.read_parquet(Path(a.gl_run) / "trial_balance.parquet") if a.gl_run else None
    r = run_invoice_pipeline(a.file, a.run_id, InvoiceConfig(entity=a.entity, data_provenance=a.provenance,
                             date_order=a.date_order, unit_scale=a.unit_scale, currency=a.currency),
                             payments_file=a.payments, tb=tb, out_dir=a.out)
    _print_checks("invoices", r.gate, r.checks, f"{r.invoices_df.height} documents")
    return _code(r.gate, a.strict)


def cmd_package(a):
    from src.fde.package.gate import build_package
    p = build_package(a.runs, a.out)
    print(f"[{p.gate.value:>18}] package   provenance={p.provenance_label}  -> {p.package_path}")
    for c in p.cross_checks:
        if not c["passed"]:
            print(f"   - {c['name']}: {c['detail']}")
    return _code(p.gate, a.strict)


def cmd_verify(a):
    from src.fde.package.gate import verify_package
    v = verify_package(a.package)
    print(json.dumps(v)); return 0 if v["ok"] else 2


def cmd_evidence(a):
    from src.fde.evidence.pack import build_evidence
    rows = build_evidence(a.runs_root, a.out, a.json)
    print(f"{len(rows)} runs -> {a.out}"); return 0


def cmd_matrix(a):
    from src.fde.ai.matrix import run_matrix, render_markdown
    rows = run_matrix(a.specs, a.golden_dir, agents=a.agents)
    md = render_markdown(rows)
    Path(a.out).write_text(md); print(md); return 0


def cmd_demo(a):
    """The whole system on one synthetic startup: generate messy exports -> 4 pipelines -> package -> evidence."""
    import polars as pl
    from src.fde.synthetic.startup_world import generate_world
    from src.fde.synthetic.exporters import export_gl, export_mrr, export_budget, export_invoices, export_payments
    from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
    from src.fde.saas.pipeline import run_mrr_pipeline, MRRConfig
    from src.fde.planning.pipeline import run_plan_pipeline, PlanConfig
    from src.fde.billing.pipeline import run_invoice_pipeline, InvoiceConfig
    from src.fde.package.gate import build_package, verify_package
    from src.fde.evidence.pack import build_evidence

    out = Path(a.out); inp, runs = out / "inputs", out / "runs"
    c, coa = _coa(a.coa)
    w = generate_world(seed=a.seed)
    print(f"Synthetic startup {w.entity}: {len(w.customers)} customers, {len(w.invoices)} invoices, {len(w.entries)} journal entries")
    export_gl(w, inp / "gl_quickbooks.xlsx", "quickbooks", coa); export_mrr(w, inp / "subscriptions.xlsx", "subscriptions")
    export_budget(w, inp / "budget.xlsx", coa); export_invoices(w, inp / "invoices.xlsx"); export_payments(w, inp / "payments.xlsx")
    print(f"Wrote messy exports to {inp}\n")
    P = "synthetic"
    gl = run_gl_pipeline(inp / "gl_quickbooks.xlsx", "demo_gl", GLConfig(entity=w.entity, data_provenance=P, date_order="MDY", coa_version=c.version), coa, out_dir=runs / "demo_gl")
    _print_checks("gl", gl.gate, gl.checks, f"{gl.journal_df.height} lines")
    mr = run_mrr_pipeline(inp / "subscriptions.xlsx", "demo_mrr", MRRConfig(entity=w.entity, data_provenance=P, input_kind="subscriptions", horizon=w.months[-1]),
                          approved_distinct=[("Blue River Analytics Inc.", "Blue River Analytic Labs Inc.")], out_dir=runs / "demo_mrr")
    _print_checks("mrr", mr.gate, mr.checks, f"{mr.extension['customers']} customers")
    pr = run_plan_pipeline(inp / "budget.xlsx", "demo_plan", PlanConfig(entity=w.entity, data_provenance=P, coa_version=c.version), coa,
                           actuals=gl.derived.pnl, out_dir=runs / "demo_plan")
    _print_checks("plan", pr.gate, pr.checks, f"{pr.plan_df.height} plan lines")
    iv = run_invoice_pipeline(inp / "invoices.xlsx", "demo_inv", InvoiceConfig(entity=w.entity, data_provenance=P, as_of=w.as_of, date_order="MDY"),
                              payments_file=inp / "payments.xlsx", tb=gl.tb_df, approved_distinct=[("Blue River Analytics Inc.", "Blue River Analytic Labs Inc.")],
                              out_dir=runs / "demo_inv")
    _print_checks("invoices", iv.gate, iv.checks, f"{iv.invoices_df.height} documents")
    pk = build_package([runs / "demo_gl", runs / "demo_mrr", runs / "demo_plan", runs / "demo_inv"], out / "package")
    print(f"\n[{pk.gate.value:>18}] PACKAGE   provenance={pk.provenance_label}")
    for ch in pk.cross_checks:
        print(f"   {'ok ' if ch['passed'] else 'ATTN'} {ch['name']:<50} {ch['detail']}")
    v = verify_package(pk.package_path)
    build_evidence(runs, out / "EVIDENCE.md", out / "evidence.json")
    print(f"\nIntegrity re-check: {v}\nEvidence pack: {out / 'EVIDENCE.md'}\nPackage report: {out / 'package' / 'PACKAGE_REPORT.md'}")
    return _code(pk.gate, a.strict)


def _common(p, file=True):
    if file:
        p.add_argument("file")
    p.add_argument("--run-id", required=True); p.add_argument("--entity", required=True)
    p.add_argument("--provenance", default="real_anonymized", choices=["synthetic", "real_anonymized", "real_system_demo"])
    p.add_argument("--out"); p.add_argument("--date-order", choices=["DMY", "MDY"])
    p.add_argument("--unit-scale", type=int, default=1); p.add_argument("--currency", default="USD")
    p.add_argument("--strict", action="store_true", help="exit 1 on PASS_WITH_WARNINGS")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fde", description="Financial Data Engine")
    sp = ap.add_subparsers(dest="cmd", required=True)
    g = sp.add_parser("gl", help="GL / journal export -> trial balance + statements"); _common(g)
    g.add_argument("--coa", default="config/coa/startup_saas_v1.json"); g.set_defaults(fn=cmd_gl)
    m = sp.add_parser("mrr", help="MRR / subscriptions"); _common(m)
    m.add_argument("--kind", default="monthly_mrr", choices=["monthly_mrr", "wide_mrr", "subscriptions"]); m.set_defaults(fn=cmd_mrr)
    pl_ = sp.add_parser("plan", help="budget + variance"); _common(pl_)
    pl_.add_argument("--coa", default="config/coa/startup_saas_v1.json"); pl_.add_argument("--actuals", help="pnl.parquet from a gl run")
    pl_.add_argument("--sign-policy", default="as_reported", choices=["as_reported", "expense_negative", "expense_positive"]); pl_.set_defaults(fn=cmd_plan)
    i = sp.add_parser("invoices", help="invoices / AR / deferred revenue"); _common(i)
    i.add_argument("--payments"); i.add_argument("--gl-run", help="gl run dir for GL reconciliation"); i.set_defaults(fn=cmd_invoices)
    k = sp.add_parser("package", help="cross-source package gate"); k.add_argument("runs", nargs="+"); k.add_argument("--out", required=True)
    k.add_argument("--strict", action="store_true"); k.set_defaults(fn=cmd_package)
    v = sp.add_parser("verify", help="re-hash a package's artifacts"); v.add_argument("package"); v.set_defaults(fn=cmd_verify)
    e = sp.add_parser("evidence", help="evidence pack from run folders"); e.add_argument("runs_root"); e.add_argument("--out", default="EVIDENCE.md")
    e.add_argument("--json"); e.set_defaults(fn=cmd_evidence)
    mx = sp.add_parser("matrix", help="model compatibility matrix"); mx.add_argument("specs", nargs="+", help="provider:model")
    mx.add_argument("--golden-dir", default="golden_cases"); mx.add_argument("--agents", nargs="*"); mx.add_argument("--out", default="MODEL_MATRIX.md")
    mx.set_defaults(fn=cmd_matrix)
    d = sp.add_parser("demo", help="end-to-end on a synthetic startup"); d.add_argument("--out", default="demo_out")
    d.add_argument("--seed", type=int, default=7); d.add_argument("--coa", default="config/coa/startup_saas_v1.json")
    d.add_argument("--strict", action="store_true"); d.set_defaults(fn=cmd_demo)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except Exception as ex:                                  # fail loud, with a non-zero exit, never a traceback-less 0
        print(f"ERROR: {type(ex).__name__}: {ex}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
