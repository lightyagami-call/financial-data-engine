"""Phase 6 — invoices / AR / deferred revenue, reconciled against the Phase-3 GL."""
from datetime import date
import polars as pl
import pytest

from src.fde.config.coa import load_coa
from src.fde.synthetic.startup_world import generate_world
from src.fde.synthetic.exporters import export_gl, export_invoices, export_payments
from src.fde.accounting.pipeline import run_gl_pipeline, GLConfig
from src.fde.billing.pipeline import run_invoice_pipeline, InvoiceConfig
from src.fde.billing.ar import bucket, rollforward, aging, outstanding
from src.fde.billing.deferred import schedule
from src.fde.pipeline.gate import Gate

COA = load_coa("config/coa/startup_saas_v1.json").to_entries()
W = generate_world(seed=7)
CFG = InvoiceConfig(entity=W.entity, data_provenance="synthetic", as_of=W.as_of, date_order="MDY")


@pytest.fixture(scope="module")
def gl(tmp_path_factory):
    d = tmp_path_factory.mktemp("gl"); export_gl(W, d / "o.xlsx", "odoo", COA)
    return run_gl_pipeline(d / "o.xlsx", "gl", GLConfig(entity=W.entity, data_provenance="synthetic"), COA, out_dir=d / "o")


@pytest.fixture()
def files(tmp_path):
    export_invoices(W, tmp_path / "inv.xlsx"); export_payments(W, tmp_path / "pay.xlsx")
    return tmp_path / "inv.xlsx", tmp_path / "pay.xlsx"


def test_subledger_ties_to_gl_every_month_and_every_item(tmp_path, files, gl):
    r = run_invoice_pipeline(files[0], "i", CFG, payments_file=files[1], tb=gl.tb_df, out_dir=tmp_path / "o")
    assert r.gate == Gate.PASS or r.gate == Gate.PASS_WITH_WARNINGS
    bad = r.recon_df.filter(~pl.col("ties"))
    assert bad.height == 0, bad
    assert set(r.recon_df["item"].unique()) == {"ar", "deferred_revenue", "revenue", "sales_tax"}
    assert r.checks["ar_rollforward_closes"] and r.checks["no_silent_drops"]


def test_ar_closing_matches_independent_truth(tmp_path, files, gl):
    r = run_invoice_pipeline(files[0], "i", CFG, payments_file=files[1], tb=gl.tb_df, out_dir=tmp_path / "o")
    assert r.extension["ar_closing_minor"] == W.truth["ar_closing_minor"]
    assert r.extension["credit_notes"] == 3
    assert r.invoices_df.filter(pl.col("doc_type") == "credit_note").height == 3


def test_rollforward_identity_exact(tmp_path, files):
    r = run_invoice_pipeline(files[0], "i", CFG, payments_file=files[1], out_dir=tmp_path / "o")
    prev = 0
    for x in r.rollforward_df.iter_rows(named=True):
        assert x["opening_ar"] == prev
        assert x["opening_ar"] + x["invoiced"] - x["credit_notes"] - x["payments"] == x["closing_ar"] == x["closing_ar_recomputed"]
        prev = x["closing_ar"]


def test_planted_defects_quarantined_with_reasons(tmp_path):
    export_invoices(W, tmp_path / "inv.xlsx", defects=True); export_payments(W, tmp_path / "pay.xlsx", defects=True)
    r = run_invoice_pipeline(tmp_path / "inv.xlsx", "d", CFG, payments_file=tmp_path / "pay.xlsx", out_dir=tmp_path / "o")
    q = pl.read_parquet(tmp_path / "o" / "quarantine.parquet")
    reasons = sorted(q["reason"].to_list())
    assert reasons.count("duplicate_invoice") == 1 and reasons.count("unresolved_customer") == 1
    assert reasons.count("data_error") == 1 and reasons.count("unresolved") == 1        # bad total, orphan payment
    assert r.checks["payments_reference_known_invoices"] is False
    assert r.checks["no_duplicate_invoice_ids"] is False and r.gate == Gate.PASS_WITH_WARNINGS
    assert r.checks["no_silent_drops"] and r.checks["ar_rollforward_closes"]


def test_a_tampered_gl_is_detected_by_the_recon(tmp_path, files, gl):
    tb = gl.tb_df.with_columns(pl.when((pl.col("account_code") == "1100") & (pl.col("period") == W.months[4]))
                               .then(pl.col("cum_net_minor") + 100).otherwise(pl.col("cum_net_minor")).alias("cum_net_minor"))
    r = run_invoice_pipeline(files[0], "t", CFG, payments_file=files[1], tb=tb, out_dir=tmp_path / "o")
    assert r.checks["ar_ties_to_gl"] is False and r.gate == Gate.PASS_WITH_WARNINGS
    d = r.recon_df.filter(~pl.col("ties"))
    assert d.height == 1 and d["diff_minor"][0] == -100


def test_identity_shared_with_phase4_keys(tmp_path, files):
    from src.fde.saas.pipeline import run_mrr_pipeline, MRRConfig
    from src.fde.synthetic.exporters import export_mrr
    export_mrr(W, tmp_path / "m.xlsx", "subscriptions")
    m = run_mrr_pipeline(tmp_path / "m.xlsx", "m", MRRConfig(entity=W.entity, data_provenance="synthetic", input_kind="subscriptions",
                         horizon=W.months[-1]), out_dir=tmp_path / "om")
    i = run_invoice_pipeline(files[0], "i", CFG, payments_file=files[1], out_dir=tmp_path / "oi")
    assert set(i.invoices_df["customer_key"].unique().to_list()) <= set(m.panel)       # every invoiced customer exists in MRR


def test_aging_buckets_and_schedule_unit():
    assert [bucket(d) for d in (-5, 0, 1, 30, 31, 60, 61, 90, 91)] == ["not_due", "not_due", "1-30", "1-30", "31-60", "31-60", "61-90", "61-90", "90+"]
    s = schedule({"issue_date": date(2025, 1, 10), "service_start": date(2025, 1, 10), "amount_minor": 100, "months": 3})
    assert sum(s.values()) == 100 and list(s.values()) == [33, 33, 34]                 # remainder to the last month, exact
    docs = [{"invoice_id": "A", "doc_type": "invoice", "customer_key": "c", "issue_date": date(2025, 1, 1), "due_date": date(2025, 1, 31),
             "amount_minor": 1000, "tax_minor": 0}]
    pays = [{"invoice_id": "A", "date": date(2025, 2, 10), "amount_minor": 400}]
    assert outstanding(docs, pays, date(2025, 2, 28)) == {"A": 600}
    assert aging(docs, pays, date(2025, 4, 30))[0]["bucket"] == "61-90"
