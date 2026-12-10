"""Phase 4 — customers / MRR / identity. Truth = the generator's MRR model, independent of engine code."""
from datetime import date
import polars as pl
import pytest

from src.fde.synthetic.startup_world import generate_world
from src.fde.synthetic.exporters import export_mrr
from src.fde.saas.pipeline import run_mrr_pipeline, MRRConfig
from src.fde.saas.identity import canonical, resolve_names
from src.fde.saas.mrr import movements, waterfall, verify_waterfall, kpis, expand_subscription, recon_mrr_revenue, monthly_amount
from src.fde.pipeline.gate import Gate

W = generate_world(seed=7)


def _cfg(kind, **kw):
    return MRRConfig(entity=W.entity, data_provenance="synthetic", input_kind=kind, **kw)


def _truth_by_period():
    return {date.fromisoformat(k): v for k, v in W.truth["mrr_total"].items()}


@pytest.mark.parametrize("kind", ["monthly_mrr", "wide_mrr", "subscriptions"])
def test_every_input_shape_reproduces_the_true_mrr(tmp_path, kind):
    f = tmp_path / f"{kind}.xlsx"; export_mrr(W, f, kind)
    r = run_mrr_pipeline(f, kind, _cfg(kind, horizon=W.months[-1]), out_dir=tmp_path / "o")
    got = {row["period"]: row["closing_mrr"] for row in r.waterfall_df.iter_rows(named=True)}
    truth = _truth_by_period()
    assert got == {p: truth[p] for p in got} and set(truth) <= set(got)
    assert r.checks["waterfall_closes"] and r.checks["customer_period_contract_valid"] and r.checks["no_silent_drops"]


def test_waterfall_identity_is_exact_every_month(tmp_path):
    f = tmp_path / "m.xlsx"; export_mrr(W, f, "monthly_mrr")
    r = run_mrr_pipeline(f, "w", _cfg("monthly_mrr"), out_dir=tmp_path / "o")
    prev = 0
    for w in r.waterfall_df.iter_rows(named=True):
        assert w["opening_mrr"] == prev
        assert w["opening_mrr"] + w["new"] + w["reactivation"] + w["expansion"] - w["contraction"] - w["churn"] == w["closing_mrr"]
        prev = w["closing_mrr"]


def test_wide_total_row_is_reconciled_not_dropped(tmp_path):
    f = tmp_path / "w.xlsx"; export_mrr(W, f, "wide_mrr")
    r = run_mrr_pipeline(f, "w", _cfg("wide_mrr"), out_dir=tmp_path / "o")
    assert r.extension["total_rows_reconciled"] == len(W.months)
    assert r.checks["sheet_totals_tie"]
    # tamper with one total -> must be flagged
    from openpyxl import load_workbook
    wb = load_workbook(f); ws = wb.active; ws.cell(row=ws.max_row, column=3).value += 1; wb.save(f)
    r2 = run_mrr_pipeline(f, "w2", _cfg("wide_mrr"), out_dir=tmp_path / "o2")
    assert r2.checks["sheet_totals_tie"] is False and r2.gate == Gate.PASS_WITH_WARNINGS


def test_identity_variants_merge_but_near_duplicates_do_not(tmp_path):
    f = tmp_path / "m.xlsx"; export_mrr(W, f, "monthly_mrr")
    r = run_mrr_pipeline(f, "i", _cfg("monthly_mrr"), out_dir=tmp_path / "o")
    # 40 true customers; case/punctuation/legal-suffix variants must collapse onto the true count
    assert r.extension["customers"] == 40
    # the deliberately confusable pair is NOT auto-merged; it is queued for a human
    pairs = [(q["a"], q["b"]) for q in r.review_queue]
    assert ("blue river analytic labs", "blue river analytics") in [tuple(sorted(p)) for p in pairs]
    assert r.gate == Gate.PASS_WITH_WARNINGS and r.checks["identity_review_queue_empty"] is False


def test_approved_distinct_clears_the_queue(tmp_path):
    f = tmp_path / "m.xlsx"; export_mrr(W, f, "monthly_mrr")
    r = run_mrr_pipeline(f, "i", _cfg("monthly_mrr"), approved_distinct=[("Blue River Analytics Inc.", "Blue River Analytic Labs Inc.")],
                         out_dir=tmp_path / "o")
    assert r.review_queue == [] and r.gate == Gate.PASS


def test_billing_and_crm_names_resolve_to_the_same_keys(tmp_path):
    a, b = tmp_path / "a.xlsx", tmp_path / "b.xlsx"
    export_mrr(W, a, "monthly_mrr"); export_mrr(W, b, "subscriptions")
    ra = run_mrr_pipeline(a, "a", _cfg("monthly_mrr"), out_dir=tmp_path / "oa")
    rb = run_mrr_pipeline(b, "b", _cfg("subscriptions", horizon=W.months[-1]), out_dir=tmp_path / "ob")
    assert set(ra.panel) == set(rb.panel)                      # cross-source customer keys are stable
    assert ra.panel == rb.panel                                # and the panels are identical


def test_bad_rows_are_quarantined_not_dropped(tmp_path):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.append(["Customer", "Month", "MRR"])
    ws.append(["Acme Inc", "Jan-25", "100"]); ws.append(["", "Jan-25", "5"]); ws.append(["Bob LLC", "Smarch-25", "5"])
    ws.append(["Bob LLC", "Jan-25", "-5"]); ws.append(["Bob LLC", "Jan-25", "abc"])
    f = tmp_path / "b.xlsx"; wb.save(f)
    r = run_mrr_pipeline(f, "b", _cfg("monthly_mrr"), out_dir=tmp_path / "o")
    assert r.quarantined == 4 and r.checks["no_silent_drops"]


def test_movement_classification_unit():
    p = [date(2025, m, 28) for m in range(1, 8)]
    panel = {"X": {p[0]: 100, p[1]: 150, p[2]: 120, p[3]: 0, p[5]: 200, p[6]: 200}}
    mv = {r["period"]: r["movement"] for r in movements(panel, p)}
    assert [mv[p[0]], mv[p[1]], mv[p[2]], mv[p[3]], mv[p[5]], mv[p[6]]] == \
           ["new", "expansion", "contraction", "churn", "reactivation", "flat"]
    wf = waterfall(movements(panel, p), p)
    assert verify_waterfall(wf, panel)["closes"]


def test_kpis_nrr_grr_math():
    p = [date(2025, 1, 31), date(2025, 2, 28)]
    panel = {"A": {p[0]: 100, p[1]: 150}, "B": {p[0]: 100, p[1]: 0}, "C": {p[1]: 50}}
    wf = waterfall(movements(panel, p), p)
    k = kpis(wf)[1]
    assert k["nrr"] == 0.75 and k["grr"] == 0.5 and k["logo_churn"] == 0.5     # (200+50-100)/200, (200-100)/200
    assert k["quick_ratio"] == 1.0


def test_subscription_interval_normalisation():
    assert monthly_amount(120000, "year") == 10000 and monthly_amount(30001, "quarterly") == 10000
    with pytest.raises(ValueError):
        monthly_amount(1, "fortnight")
    s = expand_subscription(120000, "annual", date(2025, 1, 15), date(2025, 4, 1), date(2025, 12, 31))
    assert sorted(s) == [date(2025, 1, 31), date(2025, 2, 28), date(2025, 3, 31)]


def test_mrr_vs_gl_revenue_reconciles_exactly_on_the_coherent_world(tmp_path):
    """The cross-phase check: MRR (Phase 4) vs subscription revenue from the GL (Phase 3), explained by credit notes."""
    from collections import defaultdict
    from src.fde.core.periods import month_end
    rev = defaultdict(int)
    for e in W.entries:
        for a, dr, cr in e["lines"]:
            if a == "4010":
                rev[month_end(e["date"].year, e["date"].month)] += cr - dr
    cn = defaultdict(int)
    for i in W.invoices:
        if i["doc_type"] == "credit_note":
            cn[month_end(i["issue_date"].year, i["issue_date"].month)] += i["amount_minor"]
    rec = recon_mrr_revenue(_truth_by_period(), dict(rev), dict(cn), tolerance_pct=0.0)
    assert all(r["unexplained_minor"] == 0 for r in rec), [r for r in rec if r["unexplained_minor"]]


def test_canonical_and_identity_unit():
    assert canonical("ACME, INC.") == canonical("Acme Incorporated") == "acme"
    r = resolve_names(["Acme Inc", "ACME Corp.", "Beta LLC"])
    assert len(set(r.mapping.values())) == 2
    m = resolve_names(["Acme Inc", "Acmee Labs"], approved_merges=[("Acme Inc", "Acmee Labs")])
    assert len(set(m.mapping.values())) == 1


@pytest.mark.parametrize("name", ["株式会社テスト", "ООО Ромашка", "شركة النور", "Müller & Söhne GmbH", "Ångström AB"])
def test_non_latin_and_accented_customer_names_are_never_erased(name):
    """Regression (found by hypothesis): ascii-only canonicalisation turned these into '' -> 'unresolved customer'."""
    assert canonical(name) != ""
    r = resolve_names([name])
    assert r.unresolved == [] and len(r.mapping) == 1


def test_accent_and_case_variants_collapse():
    assert canonical("Müller & Söhne GmbH") == canonical("MULLER AND SOHNE gmbh")
