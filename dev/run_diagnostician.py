"""Diagnostician CLI — python dev/run_diagnostician.py <run_id> <check_type>"""
import sys
sys.path.insert(0, ".")
from pathlib import Path
import polars as pl

from src.fde.ai.guardian import Guardian, CheckStatus
from src.fde.ai.diagnostician import Diagnostician


def auto_section_map():
    for p in [Path("data/raw/finch/finch_000_bs_long.xlsx"),
              Path("data/raw/finch/finch_000_bs_long_withperiod.xlsx")]:
        if p.exists():
            bs = pl.read_excel(p)
            if "Account_Code" in bs.columns and "Section" in bs.columns:
                return {str(r["Account_Code"]): r["Section"] for r in bs.iter_rows(named=True)}
    return None


def main():
    if len(sys.argv) < 3:
        print("Usage: python dev/run_diagnostician.py <run_id> <pnl|bs|cf>")
        sys.exit(1)

    run_id = sys.argv[1]
    check_type = sys.argv[2]
    ledger = Path(f"outputs/{run_id}/ledger.parquet")

    section_map = auto_section_map() if check_type == "bs" else None
    verdict = Guardian().validate(ledger, run_id, check_type, section_map=section_map)

    if verdict.verdict == CheckStatus.PASS:
        print(f"Guardian PASS — no diagnosis needed ({run_id})")
        return

    print(f"Guardian {verdict.verdict.value} — running Diagnostician...")
    diag = Diagnostician()
    result = diag.diagnose(verdict, trace_path=Path(f"outputs/{run_id}/trace.jsonl"))

    print("=" * 70)
    if result.diagnosis:
        d = result.diagnosis
        print(f"Root cause : {d.root_cause}")
        print(f"Confidence : {d.confidence:.0%}")
        print(f"Fix        : {d.suggested_fix}")
        print(f"\nEvidence:")
        for ev in d.evidence:
            print(f"  - [{ev.source}] {ev.claim}")
    else:
        print("No diagnosis produced")
    
    print(f"\nVerification: {'PASS' if result.verification_passed else 'NEEDS REVIEW'}")
    print(f"Cost: ${result.llm_cost_usd:.6f}")
    print(f"Human review required: {result.human_review_required}")

    out = Path(f"outputs/{run_id}/diagnosis.json")
    out.write_text(result.model_dump_json(indent=2))
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
