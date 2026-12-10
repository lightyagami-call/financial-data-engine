"""CLI: run golden cases. python dev/eval.py [--agent NAME] [--verbose]"""
import sys
sys.path.insert(0, ".")
import argparse
import json
from pathlib import Path

from src.fde.ai.eval.case import GoldenCase
from src.fde.ai.eval.runner import run_case
from src.fde.ai.eval.metrics import aggregate
from src.fde.ai.eval.report import render_report


def load_cases(golden_dir: Path, agent_filter: str | None) -> list[GoldenCase]:
    cases = []
    for f in sorted(golden_dir.glob("*.json")):
        data = json.loads(f.read_text())
        if isinstance(data, list):
            items = data
        else:
            items = [data]
        for item in items:
            case = GoldenCase(**item)
            if agent_filter and case.agent != agent_filter:
                continue
            cases.append(case)
    return cases


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--agent", help="Filter by agent name")
    p.add_argument("--verbose", "-v", action="store_true")
    p.add_argument("--golden-dir", default="golden_cases")
    p.add_argument("--report", default="eval_report.md")
    args = p.parse_args()

    golden_dir = Path(args.golden_dir)
    if not golden_dir.exists():
        print(f"No golden cases directory: {golden_dir}")
        sys.exit(1)

    cases = load_cases(golden_dir, args.agent)
    if not cases:
        print("No cases found")
        sys.exit(1)

    print(f"Running {len(cases)} cases...")
    print()

    results = []
    for case in cases:
        result = run_case(case)
        results.append(result)
        status = "PASS" if result.passed else "FAIL"
        print(f"  [{status}] {result.case_id:<30} ({result.latency_ms:>6.1f}ms)  {result.reason}")

    m = aggregate(results)
    print()
    print("=" * 70)
    print(f"TOTAL: {m['passed']}/{m['total']} passed ({m['accuracy']:.1%})")
    print(f"Cost : ${m['total_cost_usd']:.4f}")
    print(f"Time : {m['total_latency_ms']:.0f}ms")
    print("=" * 70)
    for agent, stats in m["by_agent"].items():
        print(f"  {agent:<15} {stats['passed']}/{stats['total']} ({stats['accuracy']:.1%})")

    if args.verbose:
        print()
        print("=== Details ===")
        for r in results:
            if not r.passed:
                print(f"\n{r.case_id}:")
                print(f"  reason: {r.reason}")
                print(f"  actual: {r.actual_output}")

    report_path = render_report(results, Path(args.report))
    print(f"\nReport: {report_path}")


if __name__ == "__main__":
    main()
