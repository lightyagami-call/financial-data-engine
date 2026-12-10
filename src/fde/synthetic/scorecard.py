"""
Synthetic scorecard — doc §5.1, §5.2.
N seeds chalata hai, known truth se compare karta hai.
Metrics: correct, wrong_value, silent_drop, false_quarantine, false_resolution.
"""

import copy
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl

from src.fde.pipeline.mapper import COAEntry
from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.pipeline.gate import Gate
from src.fde.synthetic.injector import generate_messy_pnl


@dataclass
class SeedScore:
    seed: int
    total: int
    correct: int
    wrong_value: int
    silent_drop: int
    false_quarantine: int
    false_resolution: int
    resolved_count: int
    quarantined_count: int
    accuracy: float
    gate: Gate
    details: list[dict] = field(default_factory=list)


def _default_coa() -> list[COAEntry]:
    return [
        COAEntry("4000", "Revenue", aliases=["Sales"]),
        COAEntry("5000", "Cost of Goods Sold", aliases=["COGS"]),
    ]


def score_seed(
    seed: int,
    n_rows: int = 10,
    coa: Optional[list[COAEntry]] = None,
    approvals: Optional[dict[str, str]] = None,
    promotions: Optional[dict[str, str]] = None,
    only_clean: bool = False,
    out_dir: Optional[Path] = None,
) -> SeedScore:
    coa = copy.deepcopy(coa) if coa else _default_coa()
    approvals = approvals or {}
    promotions = promotions or {}

    with tempfile.TemporaryDirectory() as tmp:
        messy_path, truths = generate_messy_pnl(
            seed=seed, n_rows=n_rows, only_clean=only_clean,
            output_path=Path(tmp) / "messy.xlsx",
        )
        config = PipelineConfig(
            label_column="Account", amount_column="Amount",
            entity="TEST_ENTITY", period=date(2024, 12, 31),
            measure_type="flow", data_provenance="synthetic",
        )
        run_out = Path(tmp) / "out"
        result = run_pipeline(
            file_path=messy_path, run_id=f"seed_{seed}",
            config=config, coa=coa,
            approvals=approvals, promotions=promotions,
            out_dir=run_out, approval_date=date(2024, 12, 31),
        )
        ledger = pl.read_parquet(result.ledger_path)
        quarantine = pl.read_parquet(result.quarantine_path)

    ledger_by_row = {row["source_row"]: row for row in ledger.iter_rows(named=True)}
    quarantine_by_row = {row["source_row"]: row for row in quarantine.iter_rows(named=True)}

    correct = wrong_value = silent_drop = false_q = false_r = 0
    details = []

    for truth in truths:
        lr = ledger_by_row.get(truth.source_row)
        qr = quarantine_by_row.get(truth.source_row)

        if truth.expected_kind == "resolved":
            if lr is not None:
                if lr["amount_minor"] == truth.expected_amount_minor and \
                   lr["account_code"] == truth.expected_account:
                    correct += 1
                    details.append({"row": truth.source_row, "status": "correct"})
                else:
                    wrong_value += 1
                    details.append({
                        "row": truth.source_row, "status": "wrong_value",
                        "expected": (truth.expected_account, truth.expected_amount_minor),
                        "actual": (lr["account_code"], lr["amount_minor"]),
                    })
            elif qr is not None:
                false_q += 1
                details.append({"row": truth.source_row, "status": "false_quarantine"})
            else:
                silent_drop += 1
                details.append({"row": truth.source_row, "status": "silent_drop"})

        elif truth.expected_kind == "quarantined":
            if qr is not None:
                correct += 1
                details.append({"row": truth.source_row, "status": "correct_quarantined"})
            elif lr is not None:
                false_r += 1
                details.append({"row": truth.source_row, "status": "false_resolution"})
            else:
                silent_drop += 1
                details.append({"row": truth.source_row, "status": "silent_drop"})

        elif truth.expected_kind == "needs_approval":
            approved = truth.raw_label in approvals or truth.raw_label in promotions
            if approved:
                if lr is not None:
                    correct += 1
                    details.append({"row": truth.source_row, "status": "correct_approved"})
                elif qr is not None:
                    # amount may be unparseable even after approval
                    correct += 1
                    details.append({"row": truth.source_row, "status": "correct_approved_but_data_error"})
                else:
                    silent_drop += 1
                    details.append({"row": truth.source_row, "status": "silent_drop"})
            else:
                if qr is not None:
                    correct += 1
                    details.append({"row": truth.source_row, "status": "correct_quarantined"})
                else:
                    silent_drop += 1
                    details.append({"row": truth.source_row, "status": "silent_drop"})

    return SeedScore(
        seed=seed, total=len(truths), correct=correct,
        wrong_value=wrong_value, silent_drop=silent_drop,
        false_quarantine=false_q, false_resolution=false_r,
        resolved_count=ledger.height, quarantined_count=quarantine.height,
        accuracy=(correct / len(truths) if truths else 0.0),
        gate=result.gate, details=details,
    )


def run_scorecard(
    n_seeds: int = 5,
    n_rows: int = 10,
    coa: Optional[list[COAEntry]] = None,
    approvals: Optional[dict[str, str]] = None,
    promotions: Optional[dict[str, str]] = None,
    only_clean: bool = False,
) -> dict:
    per_seed = []
    for seed in range(n_seeds):
        per_seed.append(score_seed(
            seed=seed, n_rows=n_rows, coa=coa,
            approvals=approvals, promotions=promotions,
            only_clean=only_clean,
        ))
    total = sum(r.total for r in per_seed)
    correct = sum(r.correct for r in per_seed)
    return {
        "n_seeds": n_seeds,
        "n_rows_per_seed": n_rows,
        "total": total,
        "correct": correct,
        "wrong_value": sum(r.wrong_value for r in per_seed),
        "silent_drop": sum(r.silent_drop for r in per_seed),
        "false_quarantine": sum(r.false_quarantine for r in per_seed),
        "false_resolution": sum(r.false_resolution for r in per_seed),
        "resolved_total": sum(r.resolved_count for r in per_seed),
        "quarantined_total": sum(r.quarantined_count for r in per_seed),
        "accuracy": (correct / total) if total else 0.0,
        "per_seed": per_seed,
    }
