"""
Pipeline orchestrator — doc §4.3.
Reader → Cleaner → Mapper → Fuzzy fix → Validator → Output → Manifest → Gate.
"""

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Literal, Optional

import polars as pl

from src.fde.guards.cleaner_selfcheck import (
    verify_cleaner_output, CleanerSelfCheckError,
)
from src.fde.obs import RunContext
from src.fde.guards import (
    preflight_check, PreflightError,
    check_reader_invariant,
    check_mapper_integrity,
    check_output_invariant,
    postflight_check,
    InvariantError,
)
from src.fde.contract import (
    HandoffManifest, ControlTotal, Provenance, CONTRACT_VERSION,
)
from src.fde.audit import (
    write_cell_fixes, write_row_disposition,
    RowDisposition, MappingEvidence, save_recipe,
)
from src.fde.pipeline.reader import read_excel, ReaderStrategy
from src.fde.pipeline.cleaner import apply_cleaner
from src.fde.pipeline.mapper import (
    COAMapper, COAEntry, promote_fuzzy,
)
from src.fde.pipeline.validator.schemas import validate_ledger
from src.fde.pipeline.output.manifest_writer import (
    write_manifest, hash_file, hash_recipe,
)
from src.fde.pipeline.gate import (
    Gate, decide_gate, QuarantineRow, write_quarantine,
)
from src.fde.core.money import to_minor, MoneyError
from src.fde.core.periods import parse_period, PeriodError
from src.fde.core.signs import apply_sign_policy, audit_sign_mix, SignAudit
from src.fde.core.control_totals import reconcile_totals


@dataclass
class PipelineConfig:
    label_column: str
    amount_column: str
    entity: str
    period: date
    measure_type: Literal["flow", "balance"]
    data_provenance: Provenance
    engine_version: str = "0.1.0"
    coa_version: str = "1.0.0"
    period_column: Optional[str] = None  # per-row period; unparseable rows are QUARANTINED (never defaulted)
    # --- v1.1: explicit, declared, audited ---
    source_type: Optional[str] = None     # pnl|bs|cf|tb|...; inferred from measure_type if None
    sign_policy: str = "as_reported"      # as_reported | expense_negative | expense_positive
    sign_overrides: Optional[dict] = None # {label: "flip"|"keep"} reviewer-approved exceptions
    unit_scale: int = 1                   # 1_000_000 when the sheet says "in millions"
    currency: str = "USD"
    date_order: Optional[str] = None      # "DMY" | "MDY" for ambiguous dd/mm dates


@dataclass
class PipelineResult:
    gate: Gate
    run_id: str
    out_dir: Path
    manifest_path: Path
    ledger_path: Path
    quarantine_path: Path
    fixes_path: Path
    recipe_path: Path
    row_counts: dict
    quarantine_count: int
    evidence_count: int
    ledger_df: pl.DataFrame = field(repr=False, default=None)


def run_pipeline(
    file_path: Path,
    run_id: str,
    config: PipelineConfig,
    coa: list[COAEntry],
    approvals: Optional[dict[str, str]] = None,
    promotions: Optional[dict[str, str]] = None,
    rules: Optional[list[tuple[str, str]]] = None,
    fuzzy_threshold: float = 0.85,
    fail_ratio: float = 0.10,
    out_dir: Optional[Path] = None,
    approval_date: Optional[date] = None,
) -> PipelineResult:
    file_path = Path(file_path)
    approvals = approvals or {}
    promotions = promotions or {}
    approval_date = approval_date or date.today()
    out_dir = Path(out_dir) if out_dir else Path("outputs") / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    trace = RunContext(run_id, out_dir)
    try:

        # 1. READ
        trace.enter("read")
        df, meta = read_excel(file_path)
        trace.exit("read", rows_out=df.height)

        # 2. CLEAN — label + amount columns only
        clean_cols = [c for c in (config.label_column, config.amount_column) if c in df.columns]
        trace.enter("clean")
        clean_df, fixes = apply_cleaner(df, columns=clean_cols, run_id=run_id)
        trace.exit("clean", rows_in=df.height, rows_out=clean_df.height, fixes=len(fixes))

        # 2.5 PREFLIGHT — halt on structure problems before wasting work
        try:
            preflight_check(clean_df, config.label_column, config.amount_column)
        except PreflightError as e:
            raise ValueError(f"PREFLIGHT FAILED: {e}") from e

        # 2.6 Reader invariant
        try:
            check_reader_invariant(meta, clean_df.height)
        except InvariantError as e:
            raise ValueError(f"READER INVARIANT: {e}") from e

        # 2.7 CLEANER SELF-CHECK
        try:
            cleaner_issues = verify_cleaner_output(
                clean_df=clean_df,
                amount_column=config.amount_column,
                cell_fixes=fixes,
            )
            for issue in cleaner_issues[:3]:
                print(f"[CLEANER WARN] row={issue.row_idx} {issue.issue}")
        except CleanerSelfCheckError as e:
            raise ValueError(f"CLEANER SELF-CHECK FAILED: {e}") from e

        # 3. MAP
        if config.label_column not in clean_df.columns:
            raise ValueError(f"Label column '{config.label_column}' not in data")
        labels = [str(v).strip() if v is not None else "" for v in clean_df[config.label_column].to_list()]
        mapper = COAMapper(coa=coa, rules=rules, fuzzy_threshold=fuzzy_threshold)
        trace.enter("map")
        results = mapper.match_many(labels)
        trace.exit("map", rows_in=clean_df.height, rows_out=len(results))
        result_by_label = {}
        for _i, _r in enumerate(results):
            _orig = labels[_i] if _i < len(labels) else _r.source_label
            result_by_label[_orig] = _r

        # 4. FUZZY FIX — 3 paths
        evidence: list[MappingEvidence] = []
        resolved_label_to_code: dict[str, str] = {}
        promoted_in_run: set[str] = set()

        for _idx, r in enumerate(results):
            label = labels[_idx] if _idx < len(labels) else r.source_label
            if r.method in ("code", "alias", "rule"):
                ev = r.to_evidence()
                if ev is not None:
                    evidence.append(ev)
                resolved_label_to_code[label] = r.account_code
            elif r.method == "fuzzy":
                if label in approvals:                                    # PATH 1
                    ev = r.to_evidence(
                        approved_by=approvals[label], approved_at=approval_date,
                    )
                    if ev is not None:
                        evidence.append(ev)
                        resolved_label_to_code[label] = r.account_code
                elif label in promotions:                                 # PATH 3
                    promote_fuzzy(mapper, label, promotions[label],
                                  "system_promote", approval_date)
                    evidence.append(MappingEvidence(
                        source_label=label,
                        account_code=promotions[label],
                        method="fuzzy+approval",
                        score=r.score,
                        approver="system_promote",
                        approved_at=approval_date,
                        reviewer_signoff=True,
                    ))
                    resolved_label_to_code[label] = promotions[label]
                    promoted_in_run.add(label)
                # else: PATH 2 — quarantine (below)
            # unresolved: quarantine (below)

        # 4.5 MAPPER INTEGRITY — critical invariant (catches bug #8)
        iter_labels = [str(v).strip() if v is not None else "" for v in clean_df[config.label_column].to_list()]
        try:
            check_mapper_integrity(
                iteration_labels=iter_labels,
                resolved_keys=set(resolved_label_to_code.keys()),
                label_column=config.label_column,
            )
        except InvariantError as e:
            raise ValueError(f"MAPPER INVARIANT: {e}") from e

        # 5. BUILD ledger rows + quarantine rows
        ledger_rows: list[dict] = []
        quarantine_rows: list[QuarantineRow] = []
        class_by_code = {e.account_code: getattr(e, "account_class", "other") for e in coa}
        sign_overrides = config.sign_overrides or {}
        sign_audit = SignAudit()
        sign_probe: list[tuple[str, int]] = []
        header_offset = meta["header_row"] + 2  # data_idx 0 -> Excel row header_offset

        for data_idx in range(clean_df.height):
            row = clean_df.row(data_idx, named=True)
            label = row.get(config.label_column)
            label_str = str(label).strip() if label is not None else ""
            excel_row = data_idx + header_offset

            if label_str in resolved_label_to_code:
                try:
                    amount_val = row.get(config.amount_column)
                    amount_minor = to_minor(amount_val, config.unit_scale, config.currency)
                except (TypeError, ValueError):   # MoneyError is a ValueError
                    quarantine_rows.append(_quarantine_for(
                        run_id, excel_row, label_str, result_by_label.get(label_str),
                        reason="data_error",
                    ))
                    continue

                row_period = config.period
                if config.period_column:
                    try:
                        row_period = parse_period(row.get(config.period_column), config.date_order)
                    except PeriodError as pe:
                        quarantine_rows.append(_quarantine_simple(
                            run_id, excel_row, label_str, "period", reason="bad_period", note=str(pe),
                        ))
                        continue

                code = resolved_label_to_code[label_str]
                acct_class = class_by_code.get(code, "other")
                sign_probe.append((acct_class, amount_minor))
                dec = apply_sign_policy(
                    amount_minor, acct_class, config.sign_policy, sign_overrides.get(label_str),
                )
                if dec.action == "conflict":
                    sign_audit.conflicts += 1
                    quarantine_rows.append(_quarantine_simple(
                        run_id, excel_row, label_str, "sign", reason="sign_conflict", note=dec.note,
                    ))
                    continue
                if dec.action == "flipped":
                    sign_audit.flipped += 1
                    if label_str in sign_overrides:
                        sign_audit.overridden += 1
                elif dec.action == "kept":
                    sign_audit.kept += 1
                amount_minor = dec.amount_minor

                ledger_rows.append({
                    "entity": config.entity,
                    "period": row_period,
                    "account_code": code,
                    "amount_minor": amount_minor,
                    "measure_type": config.measure_type,
                    "source_row": excel_row,
                })
            else:
                r = result_by_label.get(label_str)
                reason = "needs_approval" if (r and r.method == "fuzzy") else "unresolved"
                quarantine_rows.append(_quarantine_for(
                    run_id, excel_row, label_str, r, reason=reason,
                ))

        # 5.5 OUTPUT INVARIANT — before anything is written: every input row is ledger OR quarantine
        try:
            check_output_invariant(
                input_rows=clean_df.height,
                ledger_rows=len(ledger_rows),
                quarantine_rows=len(quarantine_rows),
            )
        except InvariantError as e:
            raise ValueError(f"OUTPUT INVARIANT: {e}") from e

        # 6. VALIDATE ledger
        if ledger_rows:
            ledger_df = pl.DataFrame(ledger_rows, schema={
                "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
                "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
            })
            trace.enter('validate')
            ledger_df = validate_ledger(ledger_df)
            trace.exit('validate', rows_in=ledger_df.height, rows_out=ledger_df.height)
        else:
            ledger_df = pl.DataFrame(schema={
                "entity": pl.Utf8, "period": pl.Date, "account_code": pl.Utf8,
                "amount_minor": pl.Int64, "measure_type": pl.Utf8, "source_row": pl.Int64,
            })

        # 7. WRITE artifacts
        ledger_path = out_dir / "ledger.parquet"
        ledger_df.write_parquet(ledger_path)
        fixes_path = write_cell_fixes(fixes, out_dir)
        quarantine_path = write_quarantine(quarantine_rows, out_dir)
        recipe_path = save_recipe(evidence, out_dir / "recipe.json")

        # 8. Gate
        total = clean_df.height
        quarantined = len(quarantine_rows)
        gate = decide_gate(quarantined, total, fail_ratio=fail_ratio)

        # 8.5 SELF-CHECKS that used to be hardcoded or absent
        sign_audit.mixed_classes = audit_sign_mix(sign_probe)
        control_totals, ct_ok = _control_totals(meta, clean_df, config, run_id)
        sign_consistent = (config.sign_policy != "as_reported") or not sign_audit.mixed_classes
        ct_tie = all(c.passed for c in control_totals)
        if gate == Gate.PASS and (not sign_consistent or not ct_tie or not ct_ok):
            gate = Gate.PASS_WITH_WARNINGS   # surfaced, never silent

        # 9. Manifest
        row_counts = {
            "detail": len(ledger_rows),
            "quarantined": quarantined,
            "title": len(meta["title_rows"]),
            "total": len(meta["total_rows"]),
            "blank": len(meta["blank_rows"]),
            "raw": meta["raw_row_count"],
        }
        reader_closed = (
            len(meta["title_rows"]) + (1 if meta.get("header_present", True) else 0)
            + len(meta["blank_rows"]) + len(meta["total_rows"]) + clean_df.height
            == meta["raw_row_count"]
        )
        accounted = len(ledger_rows) + quarantined == clean_df.height
        checks_passed = {
            "no_silent_drops": bool(reader_closed and accounted),   # COMPUTED, was hardcoded True
            "sign_consistent": sign_consistent,
            "control_totals_tie": ct_tie and ct_ok,
            "all_labels_resolved": quarantined == 0,
            "quarantine_below_threshold": gate != Gate.FAIL,
            "ledger_has_rows": len(ledger_rows) > 0,
        }
        manifest = HandoffManifest(
            run_id=run_id,
            engine_version=config.engine_version,
            coa_version=config.coa_version,
            recipe_hash=hash_recipe(recipe_path),
            input_hash=hash_file(file_path),
            source_type=config.source_type or ("bs" if config.measure_type == "balance" else "pnl"),
            grain="ledger_line",
            period_range=(
                (ledger_df["period"].min(), ledger_df["period"].max())
                if ledger_df.height else (config.period, config.period)
            ),
            period_basis="per_row" if config.period_column else "single",
            sign_policy=config.sign_policy,
            sign_audit=sign_audit.as_dict(),
            unit_scale=config.unit_scale,
            currency=config.currency,
            row_counts=row_counts,
            control_totals=control_totals,
            extensions={"control_totals": {"assessed": len(control_totals), "skipped_not_assessable": meta.get("_ct_skipped", 0),
                                           "rule": "only unique 'Total/Subtotal' labels are reconciled to a block sum"}},
            checks_passed=checks_passed,
            paths={
                "ledger": str(ledger_path),
                "quarantine": str(quarantine_path),
                "cell_fixes": str(fixes_path),
                "recipe": str(recipe_path),
            },
            data_provenance=config.data_provenance,
            entity=config.entity, gate=gate.value,
        )
        manifest_path = write_manifest(manifest, out_dir)

        # 8. POSTFLIGHT (warnings only)
        in_amounts = []
        for v in clean_df[config.amount_column].to_list():
            try:
                in_amounts.append(float(v) if v is not None else None)
            except (TypeError, ValueError):
                in_amounts.append(None)
        postflight_warnings = postflight_check(
            input_amounts=in_amounts,
            ledger_amounts=[r["amount_minor"] for r in ledger_rows],
            quarantine_amounts=[],
        )
        for w in postflight_warnings:
            print(f"[POSTFLIGHT WARN] {w.message}")

        trace.close(gate=gate.value if hasattr(gate, "value") else str(gate))

        return PipelineResult(
            gate=gate,
            run_id=run_id,
            out_dir=out_dir,
            manifest_path=manifest_path,
            ledger_path=ledger_path,
            quarantine_path=quarantine_path,
            fixes_path=fixes_path,
            recipe_path=recipe_path,
            row_counts=row_counts,
            quarantine_count=quarantined,
            evidence_count=len(evidence),
            ledger_df=ledger_df,
        )
    except Exception as _e:
        try:
            trace.fail(_e)
            trace.close(gate="FAIL")
        except Exception:
            pass
        raise


def _control_totals(meta, clean_df, config, run_id):
    """Reconcile the sheet's own total rows. Returns (control_totals, computed_ok)."""
    import re as _re
    all_tr = meta.get("total_row_data") or []
    # Only rows that CLAIM to be a section total ("Total ...", "Subtotal ...") and appear ONCE are assessable.
    # Derived lines (Gross profit, Net income, '700') or repeated labels (stacked multi-program sheets) are not
    # block sums, so a mismatch there is not evidence of an error -> skipped, never turned into a warning.
    claim = _re.compile(r"^\s*(grand\s+)?(sub)?total\b", _re.I)
    labels = [t["label"] for t in all_tr]
    tr = [t for t in all_tr if claim.match(t["label"] or "") and labels.count(t["label"]) == 1]
    skipped = len(all_tr) - len(tr)
    meta["_ct_skipped"] = skipped
    cols = meta.get("columns") or []
    idx = meta.get("data_row_idx") or []
    if not tr:
        return [], True
    try:
        if config.amount_column not in cols or len(idx) != clean_df.height:
            return [], False
        ci = cols.index(config.amount_column)
        raw = [None if (ci >= len(t["values"]) or t["values"][ci] is None)
               else str(t["values"][ci]) for t in tr]
        tdf, _ = apply_cleaner(
            pl.DataFrame({config.amount_column: raw}, schema={config.amount_column: pl.Utf8}),
            columns=[config.amount_column], run_id=f"{run_id}__ct",
        )
        def _f(v):
            try:
                return None if v is None else float(v)
            except (TypeError, ValueError):
                return None
        detail = [(i, _f(v)) for i, v in zip(idx, clean_df[config.amount_column].to_list())]
        totals = [(t["grid_idx"], t["label"], _f(v))
                  for t, v in zip(tr, tdf[config.amount_column].to_list())]
        return reconcile_totals(detail, totals), True
    except Exception:
        return [], False


def _quarantine_simple(run_id, source_row, label, method, reason, note=""):
    return QuarantineRow(
        run_id=run_id, source_row=source_row, source_label=label, method=method,
        top_candidate=None, top_score=None,
        candidates=[{"name": note, "score": 0.0}] if note else [],
        reason=reason,
    )


def _quarantine_for(run_id, source_row, label, r, reason):
    return QuarantineRow(
        run_id=run_id,
        source_row=source_row,
        source_label=label,
        method=r.method if r else "unresolved",
        top_candidate=(r.candidates[0][0] if (r and r.candidates) else None),
        top_score=(r.score if r else None),
        candidates=([{"name": n, "score": s} for n, s in r.candidates] if r else []),
        reason=reason,
    )
