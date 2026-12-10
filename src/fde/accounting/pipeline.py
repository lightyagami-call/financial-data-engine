"""GL/TB pipeline (Phase 3): read -> map -> entry integrity -> trial balance -> derived statements -> gate.

Architecture decisions (see docs/adr):
  * Quarantine unit is the ENTRY: a journal is never partially posted, so books stay balanced.
  * Identity A = L + E is never waivable: a violation is FAIL, not a warning (governance G1).
  * Derived statements are first-class outputs and can be tied to separately supplied statements.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl

from src.fde.accounting.gl_reader import read_gl
from src.fde.accounting.journal_checks import (
    verify_entry_balance, multi_date_entries, duplicate_entries, group_entries,
)
from src.fde.accounting.ledger import build_trial_balance, tb_balance_check, validate_hierarchy, journal_frame
from src.fde.accounting.statements import derive_statements, tie_to_supplied, Derived
from src.fde.audit import MappingEvidence, save_recipe
from src.fde.contract import HandoffManifest, ControlTotal, Provenance
from src.fde.obs import RunContext
from src.fde.pipeline.gate import Gate, decide_gate, QuarantineRow, write_quarantine
from src.fde.pipeline.mapper import COAMapper, COAEntry
from src.fde.pipeline.output.manifest_writer import write_manifest, hash_file, hash_recipe


@dataclass
class GLConfig:
    entity: str
    data_provenance: Provenance
    currency: str = "USD"
    unit_scale: int = 1
    date_order: Optional[str] = None
    amount_sign: str = "debit_positive"
    fiscal_year_start_month: int = 1
    engine_version: str = "0.2.0"
    coa_version: str = "1.0.0"
    sheet: Optional[str] = None


@dataclass
class GLResult:
    gate: Gate
    run_id: str
    out_dir: Path
    manifest_path: Path
    journal_df: pl.DataFrame
    tb_df: pl.DataFrame
    derived: Optional[Derived]
    checks: dict
    quarantined_entries: int
    quarantined_lines: int
    extension: dict = field(default_factory=dict)


def _q(run_id, row, label, reason, note="", method="gl"):
    return QuarantineRow(run_id=run_id, source_row=row, source_label=label, method=method,
                         candidates=[{"name": note, "score": 0.0}] if note else [], reason=reason)


def run_gl_pipeline(file_path, run_id: str, config: GLConfig, coa: list[COAEntry], *,
                    approvals: Optional[dict] = None, rules=None, fuzzy_threshold: float = 0.85,
                    out_dir: Optional[Path] = None, supplied_ledger: Optional[pl.DataFrame] = None,
                    fail_ratio: float = 0.10, approval_date: Optional[date] = None) -> GLResult:
    file_path = Path(file_path)
    approvals = approvals or {}
    approval_date = approval_date or date.today()
    out_dir = Path(out_dir) if out_dir else Path("outputs") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    trace = RunContext(run_id, out_dir)
    try:
        trace.enter("read")
        rd = read_gl(file_path, entity=config.entity, currency=config.currency, unit_scale=config.unit_scale,
                     date_order=config.date_order, amount_sign=config.amount_sign, sheet=config.sheet)
        trace.exit("read", rows_out=len(rd.lines))
        quarantine: list[QuarantineRow] = []
        for r in rd.rejected:
            quarantine.append(_q(run_id, r["source_row"], r["account"], r["reason"], r["detail"], "reader"))

        # ---- MAP accounts (reuse the Phase-1 mapper: same evidence/approval semantics) ----
        trace.enter("map")
        labels = sorted({l["account_label"] for l in rd.lines})
        mapper = COAMapper(coa=coa, rules=rules, fuzzy_threshold=fuzzy_threshold)
        res = dict(zip(labels, mapper.match_many(labels)))
        code_of: dict[str, str] = {}
        evidence: list[MappingEvidence] = []
        bad_label: dict[str, str] = {}
        for lab, r in res.items():
            if r.method in ("code", "alias", "rule"):
                code_of[lab] = r.account_code
            elif r.method == "fuzzy" and lab in approvals:
                code_of[lab] = r.account_code
            else:
                bad_label[lab] = "needs_approval" if r.method == "fuzzy" else "unresolved"
                continue
            ev = r.to_evidence(approved_by=approvals.get(lab), approved_at=approval_date)
            if ev is not None:
                evidence.append(ev)
        trace.exit("map", rows_in=len(labels), rows_out=len(code_of))

        # ---- ENTRY-LEVEL integrity ----
        entries = group_entries(rd.lines)
        # entries that vanished entirely at read time (every line rejected) are still LOST ENTRIES:
        # they count toward the gate, they are never silently absent
        lost_entries = {r["entry_id"] for r in rd.rejected if r["entry_id"]} - set(entries)
        bad_entries: dict[str, tuple[str, str]] = {}
        for eid, ls in entries.items():
            for l in ls:
                if l["account_label"] in bad_label:
                    bad_entries[eid] = (bad_label[l["account_label"]], f"line account '{l['account_label']}' unresolved")
                    break
        mapped_lines = [{**l, "account_code": code_of[l["account_label"]]} for l in rd.lines
                        if l["entry_id"] not in bad_entries and l["account_label"] in code_of]
        for imb in verify_entry_balance(mapped_lines):
            bad_entries[imb["entry_id"]] = ("unbalanced_entry",
                                            f"debits {imb['debit_minor']} != credits {imb['credit_minor']} (diff {imb['diff_minor']})")
        good = [l for l in mapped_lines if l["entry_id"] not in bad_entries]
        q_lines = 0
        for eid, (reason, note) in bad_entries.items():
            for l in entries[eid]:
                quarantine.append(_q(run_id, l["source_row"], l["account_label"], reason, note))
                q_lines += 1

        # ---- TB, hierarchy, statements ----
        trace.enter("derive")
        statement_of = {e.account_code: e.statement for e in coa}
        tb = build_trial_balance(good, statement_of, config.fiscal_year_start_month)
        bal = tb_balance_check(tb)
        hier_issues = validate_hierarchy(coa)
        derived, tie = None, None
        if tb.height:
            derived = derive_statements(tb, coa)
            if supplied_ledger is not None:
                src = pl.concat([derived.pnl, derived.balance_sheet]) if derived.balance_sheet.height else derived.pnl
                tie = tie_to_supplied(src, supplied_ledger)
        trace.exit("derive", rows_out=tb.height)

        # ---- gate ----
        n_entries = len(entries) + len(lost_entries)
        n_bad_entries = len(bad_entries) + len(lost_entries)
        gate = decide_gate(n_bad_entries, n_entries, fail_ratio=fail_ratio) if n_entries else Gate.FAIL
        dups, multi = duplicate_entries(good), multi_date_entries(good)
        checks = {
            "tb_debits_equal_credits": bal["balanced"],
            "assets_eq_liabilities_plus_equity": bool(derived and derived.checks["assets_eq_liabilities_plus_equity"]),
            "cash_flow_ties_to_cash_movement": bool(derived and derived.checks["cash_flow_ties_to_cash_movement"]),
            "cash_flow_fully_classified": bool(derived and derived.checks["cash_flow_fully_classified"]),
            "hierarchy_valid": not hier_issues,
            "no_duplicate_entries": not dups,
            "derived_ties_to_supplied": True if tie is None else tie["tied"],
            "no_silent_drops": bool(rd.meta["rows_accounted"]) and (len(good) + q_lines == len(rd.lines)),
            "ledger_has_rows": len(good) > 0,
        }
        hard = ("tb_debits_equal_credits", "assets_eq_liabilities_plus_equity", "ledger_has_rows")
        if any(not checks[k] for k in hard):
            gate = Gate.FAIL                       # accounting identity: never waivable (G1)
        elif gate == Gate.PASS and not all(checks.values()):
            gate = Gate.PASS_WITH_WARNINGS

        # ---- write ----
        jdf = journal_frame(good)
        paths = {
            "journal": out_dir / "journal.parquet", "trial_balance": out_dir / "trial_balance.parquet",
        }
        jdf.write_parquet(paths["journal"]); tb.write_parquet(paths["trial_balance"])
        if derived is not None:
            paths["pnl"] = out_dir / "pnl.parquet"; derived.pnl.write_parquet(paths["pnl"])
            paths["balance_sheet"] = out_dir / "balance_sheet.parquet"; derived.balance_sheet.write_parquet(paths["balance_sheet"])
            paths["cash_flow"] = out_dir / "cash_flow.parquet"; derived.cash_flow.write_parquet(paths["cash_flow"])
        paths["quarantine"] = write_quarantine(quarantine, out_dir)
        recipe_path = save_recipe(evidence, out_dir / "recipe.json"); paths["recipe"] = recipe_path

        ext = {"journal_line_count": len(good), "entry_count": n_entries - n_bad_entries,
               "quarantined_entries": n_bad_entries, "lost_entries_at_read": len(lost_entries), "tb_balance_check": bal,
               "identity": (derived.identity_detail[-1] if derived and derived.identity_detail else {}),
               "reader": {k: rd.meta[k] for k in ("layout", "skipped_total_rows", "skipped_blank_rows",
                                                  "skipped_zero_lines", "forward_filled_lines", "rejected_rows")},
               "duplicate_entry_groups": len(dups), "multi_date_entries": len(multi),
               "hierarchy_issues": hier_issues, "statement_issues": (derived.issues if derived else []),
               "tie_to_supplied": tie}
        ctot = [ControlTotal(name="total_debits_equal_total_credits", expected=float(bal["debits"]),
                             actual=float(bal["credits"]), passed=bal["debits"] == bal["credits"])]
        pr = (min(l["posting_date"] for l in good), max(l["posting_date"] for l in good)) if good else (date.today(), date.today())
        manifest = HandoffManifest(
            run_id=run_id, engine_version=config.engine_version, coa_version=config.coa_version,
            recipe_hash=hash_recipe(recipe_path), input_hash=hash_file(file_path),
            source_type="tb", grain="journal_line", period_range=pr, period_basis="per_row",
            unit_scale=config.unit_scale, currency=config.currency,
            row_counts={"detail": len(good), "quarantined": q_lines, "raw": rd.meta["raw_rows"],
                        "entries": n_entries, "quarantined_entries": n_bad_entries},
            control_totals=ctot, checks_passed=checks, paths={k: str(v) for k, v in paths.items()},
            data_provenance=config.data_provenance, entity=config.entity, gate=gate.value, extensions={"gl": json.loads(json.dumps(ext, default=str))},
        )
        mpath = write_manifest(manifest, out_dir)
        trace.close(gate=gate.value)
        return GLResult(gate, run_id, out_dir, mpath, jdf, tb, derived, checks, n_bad_entries, q_lines + len(rd.rejected), ext)
    except Exception as e:
        try:
            trace.fail(e); trace.close(gate="FAIL")
        except Exception:
            pass
        raise
