"""Invoice/AR pipeline (Phase 6)."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl
from pydantic import ValidationError

from src.fde.accounting.amounts import parse_amount
from src.fde.billing.ar import aging, rollforward, dso, outstanding, total_minor
from src.fde.billing.deferred import revenue_and_deferred, recon_to_gl
from src.fde.contract import HandoffManifest, ControlTotal, Provenance
from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError, month_end
from src.fde.core.tabular import load_table
from src.fde.grains.invoice import InvoiceLine
from src.fde.obs import RunContext
from src.fde.pipeline.gate import Gate, decide_gate, QuarantineRow, write_quarantine
from src.fde.pipeline.output.manifest_writer import write_manifest, hash_file
from src.fde.saas.identity import resolve_names
from src.fde.saas.mrr import months_between

INV_ALIASES = {
    "invoice_id": ["invoice #", "invoice no", "invoice number", "invoice id", "number", "doc no", "document number", "id"],
    "doc_type": ["type", "document type", "doc type"],
    "customer": ["customer", "customer id", "customer name", "client", "bill to", "contact", "company"],
    "issue_date": ["issue date", "invoice date", "date", "issued", "created"],
    "due_date": ["due date", "due", "payment due"],
    "subtotal": ["subtotal", "net", "net amount", "amount", "amount excl. tax", "sub total"],
    "tax": ["tax", "tax amount", "vat", "gst", "sales tax"],
    "total": ["total", "total amount", "gross", "amount incl. tax", "invoice total"],
    "currency": ["currency", "ccy"],
    "status": ["status", "state"],
    "service_start": ["service start", "period start", "service period start"],
    "months": ["term (months)", "term", "months", "service months", "billing months"],
    "ref_invoice": ["ref invoice", "original invoice", "applies to", "credit for", "reference"],
}
PAY_ALIASES = {
    "payment_id": ["payment id", "payment #", "id", "reference", "txn id"],
    "invoice_id": ["invoice #", "invoice no", "invoice number", "invoice id", "invoice"],
    "date": ["date", "payment date", "paid on", "received"],
    "amount_minor": ["amount", "payment amount", "paid", "amount received"],
}


@dataclass
class InvoiceConfig:
    entity: str
    data_provenance: Provenance
    as_of: Optional[date] = None
    currency: str = "USD"
    unit_scale: int = 1
    date_order: Optional[str] = None
    gl_codes: dict = field(default_factory=lambda: {"ar": "1100", "deferred": "2100", "revenue": "4010", "tax": "2200"})
    engine_version: str = "0.2.0"
    coa_version: str = "1.0.0"


@dataclass
class InvoiceResult:
    gate: Gate
    run_id: str
    out_dir: Path
    manifest_path: Path
    invoices_df: pl.DataFrame
    aging_df: pl.DataFrame
    rollforward_df: pl.DataFrame
    deferred_df: pl.DataFrame
    recon_df: Optional[pl.DataFrame]
    checks: dict
    quarantined: int
    review_queue: list
    extension: dict = field(default_factory=dict)


def _q(run_id, row, label, reason, note="", method="invoice"):
    return QuarantineRow(run_id=run_id, source_row=row, source_label=str(label), method=method,
                         candidates=[{"name": note, "score": 0.0}] if note else [], reason=reason)


def run_invoice_pipeline(invoice_file, run_id: str, config: InvoiceConfig, *, payments_file=None,
                         approved_merges=None, approved_distinct=None, tb: Optional[pl.DataFrame] = None,
                         out_dir: Optional[Path] = None, fail_ratio: float = 0.10) -> InvoiceResult:
    invoice_file = Path(invoice_file)
    out_dir = Path(out_dir) if out_dir else Path("outputs") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    trace = RunContext(run_id, out_dir)
    try:
        trace.enter("read")
        tbl = load_table(invoice_file, INV_ALIASES, ["invoice_id", "customer", "issue_date"], date_order=config.date_order)
        trace.exit("read", rows_out=len(tbl.rows))
        quarantine: list[QuarantineRow] = []
        money = lambda v: to_minor(parse_amount(v), config.unit_scale, config.currency)

        parsed, seen = [], {}
        for r in tbl.rows:
            iid = str(r.get("invoice_id") or "").strip()
            name = str(r.get("customer") or "").strip()
            try:
                if not iid:
                    raise ValueError("missing invoice id")
                if iid in seen:
                    quarantine.append(_q(run_id, r["_row"], iid, "duplicate_invoice", f"first seen row {seen[iid]}")); continue
                if not name:
                    quarantine.append(_q(run_id, r["_row"], iid, "unresolved_customer", "empty customer")); continue
                issue = parse_period(r["issue_date"], config.date_order)
                due = parse_period(r.get("due_date"), config.date_order) if r.get("due_date") not in (None, "") else issue
                sub = money(r.get("subtotal")); tax = money(r.get("tax")) if r.get("tax") not in (None, "") else 0
                if r.get("total") not in (None, "") and money(r["total"]) != sub + tax:
                    raise ValueError(f"line total {money(r['total'])} != subtotal+tax {sub + tax}")
                dtype = str(r.get("doc_type") or "").strip().lower()
                is_cn = dtype.startswith("credit") or dtype in ("cn", "credit note") or iid.upper().startswith("CN")
                if sub < 0 or tax < 0:
                    raise ValueError("negative amounts: credit notes must be typed, amounts are magnitudes")
                months = int(float(r["months"])) if r.get("months") not in (None, "") else 1
                sstart = parse_period(r["service_start"], config.date_order) if r.get("service_start") not in (None, "") else issue
                parsed.append({"row": r["_row"], "invoice_id": iid, "name": name, "issue_date": issue, "due_date": due,
                               "amount_minor": sub, "tax_minor": tax, "currency": str(r.get("currency") or config.currency)[:3].upper(),
                               "status_src": str(r.get("status") or "sent").strip().lower(),
                               "doc_type": "credit_note" if is_cn else "invoice", "months": months, "service_start": sstart,
                               "ref_invoice": (str(r["ref_invoice"]).strip() if r.get("ref_invoice") else None),
                               "service_period_assumed": r.get("months") in (None, "")})
                seen[iid] = r["_row"]
            except (MoneyError, PeriodError, ValueError) as e:
                quarantine.append(_q(run_id, r["_row"], iid or name, "bad_date" if isinstance(e, PeriodError) else "data_error", str(e)))

        idr = resolve_names([p["name"] for p in parsed], approved_merges, approved_distinct)
        docs = []
        for p in parsed:
            key = idr.mapping.get(p["name"])
            if key is None:
                quarantine.append(_q(run_id, p["row"], p["invoice_id"], "unresolved_customer", "name unusable")); continue
            try:
                st = p["status_src"] if p["status_src"] in ("draft", "sent", "paid", "overdue", "void") else "sent"
                InvoiceLine(entity=config.entity, invoice_id=p["invoice_id"], customer_key=key, issue_date=p["issue_date"],
                            due_date=p["due_date"], amount_minor=p["amount_minor"], tax_minor=p["tax_minor"],
                            currency=p["currency"], status=st, doc_type=p["doc_type"], source_row=p["row"])   # contract-first
            except ValidationError as e:
                quarantine.append(_q(run_id, p["row"], p["invoice_id"], "data_error", str(e)[:140])); continue
            docs.append({**p, "customer_key": key})

        # ---- payments ----
        pays, orphan, overpaid = [], 0, 0
        ids = {d["invoice_id"] for d in docs if d["doc_type"] == "invoice"}
        pay_rows_total, pay_q = 0, 0
        if payments_file:
            pt = load_table(payments_file, PAY_ALIASES, ["invoice_id", "date", "amount_minor"], date_order=config.date_order)
            pay_rows_total = len(pt.rows)
            for r in pt.rows:
                try:
                    iid = str(r["invoice_id"]).strip()
                    if iid not in ids:
                        orphan += 1; pay_q += 1
                        quarantine.append(_q(run_id, r["_row"], iid, "unresolved", "payment references unknown invoice", "payment")); continue
                    pays.append({"payment_id": str(r.get("payment_id") or ""), "invoice_id": iid,
                                 "date": parse_period(r["date"], config.date_order), "amount_minor": money(r["amount_minor"])})
                except (MoneyError, PeriodError, ValueError) as e:
                    pay_q += 1
                    quarantine.append(_q(run_id, r["_row"], r.get("invoice_id"), "data_error", str(e), "payment"))

        # ---- subledger calculations ----
        as_of = config.as_of or max([d["issue_date"] for d in docs] + [p["date"] for p in pays])
        periods = months_between(min(d["issue_date"] for d in docs), as_of)
        out_now = outstanding(docs, pays, as_of)
        overpaid = sum(1 for v in out_now.values() if v < 0)
        rf = rollforward(docs, pays, periods)
        ag = aging(docs, pays, as_of)
        rd = revenue_and_deferred(docs, periods)
        tax_by = defaultdict(int)
        for d in docs:
            pe = month_end(d["issue_date"].year, d["issue_date"].month)
            tax_by[pe] += d["tax_minor"] if d["doc_type"] == "invoice" else -d["tax_minor"]
        recon = recon_to_gl(periods, rf, rd, tax_by, tb, config.gl_codes) if tb is not None else None

        n_rows = len(tbl.rows)
        gate = decide_gate(len(quarantine) - pay_q, max(n_rows, 1), fail_ratio=fail_ratio)
        checks = {
            "ar_rollforward_closes": all(r["closes"] for r in rf),
            "every_invoice_resolves_to_customer": not any(q.reason == "unresolved_customer" for q in quarantine),
            "no_duplicate_invoice_ids": not any(q.reason == "duplicate_invoice" for q in quarantine),
            "payments_reference_known_invoices": orphan == 0,
            "no_negative_invoice_balances": overpaid == 0,   # credit balance: credit note/payment exceeds the invoice -> refund owed or unapplied credit
            "identity_review_queue_empty": not idr.review_queue,
            "service_period_declared": not any(d["service_period_assumed"] for d in docs),
            "ar_ties_to_gl": True if recon is None else all(r["ties"] for r in recon if r["item"] == "ar"),
            "deferred_revenue_ties_to_gl": True if recon is None else all(r["ties"] for r in recon if r["item"] == "deferred_revenue"),
            "revenue_ties_to_gl": True if recon is None else all(r["ties"] for r in recon if r["item"] == "revenue"),
            "sales_tax_ties_to_gl": True if recon is None else all(r["ties"] for r in recon if r["item"] == "sales_tax"),
            "no_silent_drops": ({r["_row"] for r in tbl.rows} == {d["row"] for d in docs} | {q.source_row for q in quarantine if q.method == "invoice"}),
            "ledger_has_rows": bool(docs),
        }
        if not (checks["ar_rollforward_closes"] and checks["ledger_has_rows"]):
            gate = Gate.FAIL
        elif gate == Gate.PASS and not all(checks.values()):
            gate = Gate.PASS_WITH_WARNINGS

        inv_df = pl.DataFrame([{"entity": config.entity, "invoice_id": d["invoice_id"], "doc_type": d["doc_type"],
                                "customer_key": d["customer_key"], "issue_date": d["issue_date"], "due_date": d["due_date"],
                                "amount_minor": d["amount_minor"], "tax_minor": d["tax_minor"], "currency": d["currency"],
                                "status": d["status_src"], "outstanding_minor": out_now.get(d["invoice_id"]), "source_row": d["row"]}
                               for d in docs],
                              schema={"entity": pl.Utf8, "invoice_id": pl.Utf8, "doc_type": pl.Utf8, "customer_key": pl.Utf8,
                                      "issue_date": pl.Date, "due_date": pl.Date, "amount_minor": pl.Int64, "tax_minor": pl.Int64,
                                      "currency": pl.Utf8, "status": pl.Utf8, "outstanding_minor": pl.Int64, "source_row": pl.Int64})
        ag_df = pl.DataFrame(ag, schema={"as_of": pl.Date, "customer_key": pl.Utf8, "bucket": pl.Utf8, "amount_minor": pl.Int64, "count": pl.Int64})
        rf_df = pl.DataFrame(rf); de_df = pl.DataFrame(rd)
        rc_df = pl.DataFrame(recon) if recon else None
        paths = {"invoice_line": out_dir / "invoice_line.parquet", "ar_aging": out_dir / "ar_aging.parquet",
                 "ar_rollforward": out_dir / "ar_rollforward.parquet", "deferred_revenue": out_dir / "deferred_revenue.parquet"}
        inv_df.write_parquet(paths["invoice_line"]); ag_df.write_parquet(paths["ar_aging"])
        rf_df.write_parquet(paths["ar_rollforward"]); de_df.write_parquet(paths["deferred_revenue"])
        if rc_df is not None:
            paths["gl_recon"] = out_dir / "gl_recon.parquet"; rc_df.write_parquet(paths["gl_recon"])
        paths["quarantine"] = write_quarantine(quarantine, out_dir)
        dso_rows = dso(rf)
        ext = {"as_of": str(as_of), "documents": len(docs), "credit_notes": sum(d["doc_type"] == "credit_note" for d in docs),
               "payments": len(pays), "orphan_payments": orphan, "overpaid_invoices": overpaid,
               "ar_closing_minor": rf[-1]["closing_ar"], "dso_latest": dso_rows[-1]["dso"],
               "identity_review_queue": len(idr.review_queue), "gl_recon_items": 0 if recon is None else len(recon)}
        ctot = [ControlTotal(name=f"ar_rollforward {r['period']}", expected=float(r["closing_ar_recomputed"]),
                             actual=float(r["closing_ar"]), passed=r["closes"]) for r in rf[-3:]]
        manifest = HandoffManifest(
            run_id=run_id, engine_version=config.engine_version, coa_version=config.coa_version,
            recipe_hash=hashlib.sha256(json.dumps(idr.rows, sort_keys=True).encode()).hexdigest(),
            input_hash=hash_file(invoice_file), source_type="invoice", grain="invoice_line",
            period_range=(periods[0], periods[-1]), period_basis="per_row", unit_scale=config.unit_scale, currency=config.currency,
            row_counts={"detail": len(docs), "quarantined": len(quarantine) - pay_q, "raw": n_rows, "payments_raw": pay_rows_total},
            control_totals=ctot, checks_passed=checks, paths={k: str(v) for k, v in paths.items()},
            data_provenance=config.data_provenance, entity=config.entity, gate=gate.value, extensions={"invoice": json.loads(json.dumps(ext, default=str))})
        mpath = write_manifest(manifest, out_dir)
        trace.close(gate=gate.value)
        return InvoiceResult(gate, run_id, out_dir, mpath, inv_df, ag_df, rf_df, de_df, rc_df, checks, len(quarantine),
                             idr.review_queue, ext)
    except Exception as e:
        try:
            trace.fail(e); trace.close(gate="FAIL")
        except Exception:
            pass
        raise
