"""Phase 2: BS pipeline run with balance measure_type."""
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import polars as pl
from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.config import load_coa


def main():
    inp = Path("data/raw/finch/finch_000_bs_long.xlsx")
    run_id = "finch_000_bs_v1"
    out = Path("outputs") / run_id
    out.mkdir(parents=True, exist_ok=True)

    # Add Period column (single snapshot — 2023-12-31)
    df = pl.read_excel(inp)
    df = df.with_columns(pl.lit(date(2023, 12, 31)).alias("Period"))
    temp_inp = Path("data/raw/finch/finch_000_bs_long_withperiod.xlsx")
    df.write_excel(temp_inp)

    coa_cfg = load_coa("config/coa/finch_000_bs_v1.json")

    config = PipelineConfig(
        label_column="Account_Code",
        amount_column="Amount",
        entity="FINCH_HUD_BS",
        period=date(2023, 12, 31),
        measure_type="balance",       # CRITICAL: balance, not flow
        data_provenance="real_anonymized",
        period_column="Period",
    )

    result = run_pipeline(
        file_path=temp_inp, run_id=run_id, config=config,
        coa=coa_cfg.to_entries(), rules=coa_cfg.to_rules(),
        out_dir=out, approval_date=date.today(),
    )
    print(f"\nGate       : {result.gate.value}")
    print(f"Ledger rows: {result.ledger_df.height}")
    print(f"Quarantined: {result.quarantine_count}")

    if result.quarantine_count > 0:
        q = pl.read_parquet(result.quarantine_path)
        print("\nQuarantine:")
        for r in q.group_by("source_label").len().iter_rows(named=True):
            print(f"  {r['len']:>2}x  {r['source_label']}")


if __name__ == "__main__":
    main()
