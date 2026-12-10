"""CLI: python dev/triage_quarantine.py <run_id> <coa_path>"""
import sys
sys.path.insert(0, ".")
import argparse
from pathlib import Path

from src.fde.ai.triage_agent import TriageAgent
from src.fde.config import load_coa


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_id", help="Run ID (e.g., finch_000_bs_v1)")
    p.add_argument("coa", help="Reference COA JSON path")
    p.add_argument("--output", help="Output path (default: outputs/<run_id>/triage.json)")
    args = p.parse_args()

    run_id = args.run_id
    q_path = Path(f"outputs/{run_id}/quarantine.parquet")
    trace_path = Path(f"outputs/{run_id}/trace.jsonl")
    coa_path = Path(args.coa)

    if not q_path.exists():
        print(f"Quarantine not found: {q_path}")
        sys.exit(1)

    coa = load_coa(coa_path)
    print(f"Run       : {run_id}")
    print(f"COA       : {coa.version} ({len(coa.accounts)} accounts)")
    print(f"Quarantine: {q_path}")
    print()

    print("Triaging...")
    agent = TriageAgent()
    report = agent.triage(
        run_id=run_id,
        quarantine_path=q_path,
        coa=coa,
        trace_path=trace_path if trace_path.exists() else None,
    )

    print()
    print("=" * 65)
    print(f"TRIAGE COMPLETE")
    print("=" * 65)
    s = report.stats
    print(f"  Total       : {s['total']}")
    print(f"  By type     : {s['by_type']}")
    print(f"  Avg conf    : {s['avg_confidence']}")
    print(f"  Need review : {s['human_review_required']}")
    print()

    print("Entries:")
    for e in report.entries:
        print(f"  [row {e.row_id:>2}] {e.issue_type:<15} "
              f"conf={e.confidence:.0%}  {e.source_label[:40]}")
        print(f"           Fix: {e.suggested_action[:80]}")

    out = Path(args.output) if args.output else Path(f"outputs/{run_id}/triage.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.model_dump_json(indent=2))
    print()
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
