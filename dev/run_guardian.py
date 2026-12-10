"""Guardian CLI — python dev/run_guardian.py <run_id> <check_type> [--section-map X]"""
import sys
sys.path.insert(0, ".")
from pathlib import Path
import polars as pl
from src.fde.ai.guardian import Guardian, CheckStatus


def auto_load_section_map(run_id: str):
    """Try to find section_map from known BS source files."""
    candidates = [
        Path("data/raw/finch/finch_000_bs_long.xlsx"),
        Path("data/raw/finch/finch_000_bs_long_withperiod.xlsx"),
    ]
    for p in candidates:
        if p.exists():
            bs = pl.read_excel(p)
            if "Account_Code" in bs.columns and "Section" in bs.columns:
                return {str(r["Account_Code"]): r["Section"] for r in bs.iter_rows(named=True)}
    return None


def main():
    if len(sys.argv) < 3:
        print("Usage: python dev/run_guardian.py <run_id> <pnl|bs|cf> [--section-map path.xlsx]")
        sys.exit(1)

    run_id = sys.argv[1]
    check_type = sys.argv[2]
    ledger = Path(f"outputs/{run_id}/ledger.parquet")

    if not ledger.exists():
        print(f"Ledger not found: {ledger}")
        sys.exit(1)

    section_map = None
    if "--section-map" in sys.argv:
        idx = sys.argv.index("--section-map")
        path = Path(sys.argv[idx + 1])
        bs = pl.read_excel(path)
        section_map = {str(r["Account_Code"]): r["Section"] for r in bs.iter_rows(named=True)}
    elif check_type == "bs":
        section_map = auto_load_section_map(run_id)

    guardian = Guardian()
    verdict = guardian.validate(ledger, run_id, check_type, section_map=section_map)

    print("=" * 70)
    print(f"GUARDIAN: {run_id} ({check_type})")
    print("=" * 70)
    print(f"Verdict: {verdict.verdict.value}")
    print()

    for c in verdict.checks:
        sym = {"PASS": "OK", "WARN": "!!", "FAIL": "XX"}[c.status.value]
        print(f"  [{sym}] {c.name:<12} {c.detail}")

    print()
    print(f"Facts: {verdict.facts.row_count} rows, "
          f"{verdict.facts.quarantine_count} quarantined")

    out = Path(f"outputs/{run_id}/factsheet.json")
    verdict.facts.save(out)
    print(f"Saved: {out}")

    sys.exit(0 if verdict.verdict == CheckStatus.PASS else 1)


if __name__ == "__main__":
    main()
