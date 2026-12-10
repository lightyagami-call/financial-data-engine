"""Real-file validation runner — doc §5.2 steps 1-6."""
import sys, json
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.pipeline.mapper import COAEntry
from src.fde.validation import input_hash, build_golden_sample, RealScorecard


def main():
    if len(sys.argv) < 3:
        print("Usage: python dev/run_real_validation.py <input.xlsx> <run_id>")
        sys.exit(1)

    input_file = Path(sys.argv[1])
    run_id = sys.argv[2]
    out_root = Path("outputs") / run_id
    out_root.mkdir(parents=True, exist_ok=True)

    print(f"=== Real-file validation: {input_file.name} ===")
    print(f"Run: {run_id}")
    print(f"Input hash: {input_hash(input_file)[:16]}...")
    print()

    coa = [
        COAEntry("4000", "Revenue", aliases=[
            "Sales", "NET OPERATING REVENUES", "Net Operating Revenues",
        ]),
        COAEntry("5000", "Cost of Goods Sold", aliases=[
            "COGS", "Cost of goods sold", "Cost of Goods Sold",
        ]),
        COAEntry("5100", "Gross Profit", aliases=["Gross Profit"]),
        COAEntry("6000", "Selling, General & Administrative", aliases=[
            "Selling, general and administrative expenses",
            "Selling, general", "Selling, genera",
        ]),
        COAEntry("6100", "Other Operating Expenses", aliases=[
            "Other operating", "Other operating charges",
        ]),
        COAEntry("6200", "Operating Income", aliases=["Operating Income"]),
        COAEntry("7000", "Interest Income", aliases=["Interest income"]),
        COAEntry("7100", "Interest Expense", aliases=["Interest expense"]),
        COAEntry("7200", "Equity Income", aliases=[
            "Equity income", "Equity income (loss)",
            "Equity income (loss) - net",
        ]),
        COAEntry("7300", "Other Income", aliases=[
            "Other income", "Other income (loss)",
            "Other income (loss) - net",
        ]),
        COAEntry("7400", "Income Before Tax", aliases=[
            "Income before income taxes", "Income before i",
        ]),
        COAEntry("8100", "Income Taxes", aliases=["Income taxes"]),
        COAEntry("9000", "Consolidated Net Income", aliases=[
            "CONSOLIDATED NET INCOME",
        ]),
        COAEntry("9100", "Noncontrolling Interest", aliases=[
            "Less: Net income attributable to noncontrolling in",
            "Less: Net income attributable to noncontrolling interests",
        ]),
        COAEntry("9200", "Net Income - Continuing Ops", aliases=[
            "Net income from continuing operations",
        ]),
        COAEntry("9300", "Discontinued Operations", aliases=[
            "Income (Loss) from Discontinued Operations, Net of",
            "Income (Loss) from Discontinued Operations",
            "Income (Loss) from Discontinued Operations, Net of Tax, Incl",
            "Income (Loss) from Discontinued Operations, Net of Tax, Including Port",
            "Income (Loss) from Discontinued Operations, Net of Tax, Including Portion",
            "Income (Loss) from Discontinued Operations, Net of Tax, Including Portion(s)",
            "Income (Loss) from Discontinued Operations, Net of Tax, Including Portion attributable",
            "Income (Loss) from Discontinued",
            "Income (Loss) from Discontinued Operations, Net of Tax, Including Portion Attributable to Noncontrolling Interest",
            "DISCONTINUED OPERATIONS",
        ]),
        COAEntry("9400", "Net Income Attributable", aliases=[
            "NET INCOME ATTRIBUTABLE TO SHAREOWNERS",
            "NET INCOME ATTRIBUTABLE TO SHAREOWNERS OF THE COCA",
            "NET INCOME ATTRIBUTABLE TO SHAREOWNERS OF THE COCA-COLA COMP",
            "NET INCOME ATTRIBUTABLE TO SHAREOWNERS OF THE COCA-COLA COMPANY",
            "NET INCOME ATTRIBUTABLE",
            "NET INCOME ATTR",
        ]),
    ]

    config = PipelineConfig(
        label_column="Account", amount_column="Amount",
        entity="ENT_001", period=date(2024, 12, 31),
        measure_type="flow", data_provenance="real_anonymized",
        period_column="Period",
    )

    print("[1/4] Running 8-stage pipeline...")
    result = run_pipeline(
        file_path=input_file, run_id=run_id, config=config, coa=coa,
        out_dir=out_root, approval_date=date.today(),
    )
    print(f"      Gate: {result.gate.value}")
    print(f"      Ledger rows: {result.ledger_df.height}")
    print(f"      Quarantined: {result.quarantine_count}")
    print()

    if result.quarantine_count > 0:
        import polars as pl
        qdf = pl.read_parquet(result.quarantine_path)
        print("      Remaining quarantine labels:")
        for r in qdf.group_by("source_label").len().sort("len", descending=True).iter_rows(named=True):
            print(f"        {r['len']:>3}x  {r['source_label'][:70]}")
        print()

    print("[2/4] Building golden sample...")
    plan = build_golden_sample(result.ledger_df, run_id=run_id, target_cells=300)
    print(f"      Cells: {plan.cell_count}, strata: {len(plan.strata_coverage)}")
    print()

    print("[3/4] Saving sample plan...")
    plan_path = out_root / "golden_sample_plan.json"
    plan_path.write_text(json.dumps({
        "run_id": run_id,
        "cells": [
            {"source_row": c.source_row, "engine_value": c.engine_value,
             "account_code": c.account_code, "stratum": c.stratum}
            for c in plan.cells
        ],
    }, indent=2, default=str))
    print(f"      Saved: {plan_path}")
    print()

    print("[4/4] Scorecard init...")
    score = RealScorecard(
        run_id=run_id, input_file=str(input_file),
        data_provenance="real_anonymized",
        period_range=(date(2024, 12, 31), date(2024, 12, 31)),
        gate_before_human=result.gate.value,
        ledger_rows=result.ledger_df.height,
        quarantine_rows=result.quarantine_count,
        sample_total=plan.cell_count,
    )
    (out_root / "real_scorecard.json").write_text(json.dumps({
        "run_id": score.run_id, "gate": score.gate_before_human,
        "ledger_rows": score.ledger_rows, "quarantined": score.quarantine_rows,
    }, indent=2))
    print(f"      Saved: {out_root / 'real_scorecard.json'}")
    print()
    print(f"=== NEXT: verify {plan.cell_count} cells ===")


if __name__ == "__main__":
    main()
