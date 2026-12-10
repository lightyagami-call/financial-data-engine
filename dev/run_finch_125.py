"""Run pipeline on finch_125 reshaped file."""
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.config import load_coa


def main():
    inp = Path("data/raw/finch/finch_125_long.xlsx")
    run_id = "finch_125_v1"
    out = Path("outputs") / run_id
    out.mkdir(parents=True, exist_ok=True)

    coa_cfg = load_coa("config/coa/finch_125_v1.json")
    config = PipelineConfig(
        label_column="Account_Code",
        amount_column="Amount",
        entity="FINCH_DEBT_125",
        period=date(2023, 12, 31),
        measure_type="flow",
        data_provenance="real_anonymized",
        period_column="Period",
    )

    result = run_pipeline(
        file_path=inp, run_id=run_id, config=config,
        coa=coa_cfg.to_entries(), rules=coa_cfg.to_rules(),
        out_dir=out, approval_date=date.today(),
    )
    print(f"Gate: {result.gate.value}")
    print(f"Ledger rows: {result.ledger_df.height}")
    print(f"Quarantined: {result.quarantine_count}")

    if result.quarantine_count > 0:
        import polars as pl
        q = pl.read_parquet(result.quarantine_path)
        print("\nQuarantine:")
        for r in q.group_by("source_label").len().iter_rows(named=True):
            print(f"  {r['len']:>2}x  {r['source_label']}")


if __name__ == "__main__":
    main()
