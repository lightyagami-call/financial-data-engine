"""Xero 'Receivable Invoice Detail' / 'Payable Invoice Detail' readers + reconciliation to the GL.

Real-data findings that shaped this module (Xero Demo Company):
  * Receivable detail is GROUPED BY INVOICE NUMBER (section heading row), line-level, no customer, no due date, no payments.
  * Payable detail is GROUPED BY CONTACT, invoice reference often blank.
  * Both ship 'Total' rows as formulas with no cached value (they read as 0) -> never trusted; sums are rebuilt from lines.
  * Credit notes appear as negative lines with their own Source. Voided documents appear in the report but NOT in the GL.
Everything is integer minor units. A layout that does not look like these reports raises (fail loud).
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook

from src.fde.core.money import to_minor

REC_SRC = {"Receivable Invoice": "invoice", "Receivable Credit Note": "credit_note"}
PAY_SRC = {"Payable Invoice": "invoice", "Payable Credit Note": "credit_note"}


def _m(v) -> int:
    return 0 if v is None else to_minor(Decimal(str(v)))


def _rows(path):
    return [list(r) for r in load_workbook(path, data_only=True).active.iter_rows(values_only=True)]


def _header(rows, first="invoice date"):
    for i, r in enumerate(rows[:15]):
        if r and str(r[0] or "").strip().lower() == first:
            return i, {str(h).strip().lower(): j for j, h in enumerate(r) if h is not None}
    raise ValueError(f"not a Xero invoice-detail report: no '{first}' header in the first 15 rows")


def _read(path, srcmap, group_is: str):
    rows = _rows(path)
    hi, ix = _header(rows)
    need = {"source", "gross", "tax", "status"}
    if not need <= set(ix):
        raise ValueError(f"missing columns {sorted(need - set(ix))} in {Path(path).name}")
    docs: dict = {}
    head, total_rows, n_lines = None, 0, 0
    for r in rows[hi + 1:]:
        first = r[0]
        if isinstance(first, dt.datetime):
            if head is None:
                raise ValueError("invoice line before any section heading: unknown layout")
            src = str(r[ix["source"]] or "").strip()
            if src not in srcmap:
                raise ValueError(f"unknown Source {src!r} (expected one of {sorted(srcmap)})")
            key = head if group_is == "invoice" else (head, n_lines)          # payable: one doc per line
            d = docs.setdefault(key, {"group": head, "doc_type": srcmap[src], "source": src, "date": first.date(),
                                      "status": str(r[ix["status"]] or "").strip().lower(), "gross_minor": 0, "tax_minor": 0,
                                      "lines": 0, "reference": r[ix["reference"]] if "reference" in ix else None,
                                      "invoice_total_cells": set()})
            d["gross_minor"] += abs(_m(r[ix["gross"]])); d["tax_minor"] += abs(_m(r[ix["tax"]])); d["lines"] += 1
            if "invoice total" in ix and r[ix["invoice total"]] is not None:
                d["invoice_total_cells"].add(abs(_m(r[ix["invoice total"]])))
            n_lines += 1
        elif first is not None and all(c is None for c in r[1:]):
            head = str(first).strip()
        elif first is not None and str(first).strip().lower().startswith("total"):
            total_rows += 1
    out = []
    for d in docs.values():
        tot = d.pop("invoice_total_cells")
        d["net_minor"] = d["gross_minor"] - d["tax_minor"]
        d["header_total_ties"] = (not tot) or tot == {d["gross_minor"]}
        out.append(d)
    return out, {"lines": n_lines, "documents": len(out), "total_rows_ignored": total_rows}


def read_receivable_detail(path):
    docs, meta = _read(path, REC_SRC, "invoice")
    for d in docs:
        d["invoice_id"] = d["group"]
    return docs, meta


def read_payable_detail(path):
    docs, meta = _read(path, PAY_SRC, "line")
    for d in docs:
        d["contact"] = d["group"]
    return docs, meta


def _chk(name, sub, gl):
    return {"check": name, "report_minor": sub, "gl_minor": gl, "diff_minor": sub - gl, "ties": sub == gl}


def reconcile_to_gl(recv: list, pay: list, gl_path, *, ar="Accounts Receivable", ap="Accounts Payable", tax="Sales Tax",
                    date_order=None) -> list[dict]:
    """Report totals vs GL journal lines (by account + Source). Drafts and voided documents are not in the GL by design."""
    from src.fde.accounting.gl_reader import read_gl
    lines = read_gl(gl_path, entity="X", date_order=date_order).lines
    dr, cr = defaultdict(int), defaultdict(int)
    for l in lines:
        dr[(l["account_label"], l["source"])] += l["debit_minor"]; cr[(l["account_label"], l["source"])] += l["credit_minor"]
    posted = lambda d: d["status"] not in ("draft", "voided", "deleted")
    ri = [d for d in recv if d["doc_type"] == "invoice" and posted(d)]
    rc = [d for d in recv if d["doc_type"] == "credit_note" and posted(d)]
    pi = [d for d in pay if d["doc_type"] == "invoice" and posted(d)]
    pc = [d for d in pay if d["doc_type"] == "credit_note" and posted(d)]
    S = lambda ds, k: sum(d[k] for d in ds)
    rev_cr = sum(v for (a, s), v in cr.items() if s == "Receivable Invoice" and a not in (ar, tax)) - sum(v for (a, s), v in dr.items() if s == "Receivable Invoice" and a not in (ar, tax))
    rev_dr = sum(v for (a, s), v in dr.items() if s == "Receivable Credit Note" and a not in (ar, tax)) - sum(v for (a, s), v in cr.items() if s == "Receivable Credit Note" and a not in (ar, tax))
    return [
        _chk("receivable invoices (gross) = AR debits", S(ri, "gross_minor"), dr[(ar, "Receivable Invoice")]),
        _chk("receivable invoices (net) = revenue-side credits", S(ri, "net_minor"), rev_cr),
        _chk("receivable invoices (tax) = sales-tax credits", S(ri, "tax_minor"), cr[(tax, "Receivable Invoice")]),
        _chk("receivable credit notes (gross) = AR credits", S(rc, "gross_minor"), cr[(ar, "Receivable Credit Note")]),
        _chk("receivable credit notes (net) = revenue debits", S(rc, "net_minor"), rev_dr),
        _chk("receivable credit notes (tax) = sales-tax debits", S(rc, "tax_minor"), dr[(tax, "Receivable Credit Note")]),
        _chk("payable invoices (gross) = AP credits", S(pi, "gross_minor"), cr[(ap, "Payable Invoice")]),
        _chk("payable credit notes (gross) = AP debits", S(pc, "gross_minor"), dr[(ap, "Payable Credit Note")]),
        _chk("payable invoices (tax) = sales-tax debits", S(pi, "tax_minor"), dr[(tax, "Payable Invoice")]),
    ]


def open_counts(docs: list) -> dict:
    """Documents awaiting payment ('approved'/'awaiting payment') — comparable to the counts Xero shows on its Home screen."""
    n = sum(1 for d in docs if d["doc_type"] == "invoice" and d["status"] in ("approved", "awaiting payment"))
    return {"awaiting_payment": n, "gross_minor": sum(d["gross_minor"] for d in docs if d["doc_type"] == "invoice" and d["status"] in ("approved", "awaiting payment"))}
