"""Run pipeline on Finch reshaped file."""
import sys, json
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.fde.pipeline.run import run_pipeline, PipelineConfig
from src.fde.config import load_coa
from src.fde.validation import input_hash, build_golden_sample


def main():
    inp = Path("data/raw/finch/finch_000_IS_long.xlsx")
    run_id = "finch_000_v1"
    out = Path("outputs") / run_id
    out.mkdir(parents=True, exist_ok=True)

    coa_cfg = load_coa("config/coa/finch_000_v1.json")
    coa = coa_cfg.to_entries()
    rules = coa_cfg.to_rules()

    config = PipelineConfig(
        label_column="Account_Code",   # use code directly (not description)
        amount_column="Amount",
        entity="FINCH_HUD_000",
        period=date(2023, 12, 31),
        measure_type="flow",
        data_provenance="real_anonymized",
    )

    print(f"Running {run_id}...")
    result = run_pipeline(
        file_path=inp, run_id=run_id, config=config,
        coa=coa, rules=rules,
        out_dir=out, approval_date=date.today(),
    )
    print(f"Gate: {result.gate.value}")
    print(f"Ledger rows: {result.ledger_df.height}")
    print(f"Quarantined: {result.quarantine_count}")

    if result.quarantine_count > 0:
        import polars as pl
        q = pl.read_parquet(result.quarantine_path)
        print("\nQuarantine labels:")
        for r in q.group_by("source_label").len().iter_rows(named=True):
            print(f"  {r['len']:>2}x  {r['source_label']}")


if __name__ == "__main__":
    main()
