"""Generate Week 4 baseline + summary from eval results."""
import sys
sys.path.insert(0, ".")
import json
from datetime import date
from pathlib import Path

from src.fde.ai.eval.case import GoldenCase
from src.fde.ai.eval.runner import run_case
from src.fde.ai.eval.metrics import aggregate


def main():
    # Load all cases
    cases = []
    for f in Path("golden_cases").glob("*.json"):
        data = json.loads(f.read_text())
        items = data if isinstance(data, list) else [data]
        for item in items:
            cases.append(GoldenCase(**item))

    print(f"Running {len(cases)} cases (LLM agents will take ~90s)...")
    results = [run_case(c) for c in cases]

    # Aggregate per-agent
    by_agent = {}
    for r in results:
        by_agent.setdefault(r.agent, []).append(r)

    m = aggregate(results)

    # Per-agent detail
    agent_stats = {}
    for agent, rs in by_agent.items():
        passed = sum(1 for r in rs if r.passed)
        cost = sum(r.cost_usd for r in rs)
        latency = sum(r.latency_ms for r in rs)
        agent_stats[agent] = {
            "passed": passed,
            "total": len(rs),
            "accuracy": round(passed / len(rs), 3),
            "cost_usd": round(cost, 6),
            "latency_ms": round(latency, 1),
            "deterministic": (agent == "guardian"),
        }

    # Baseline JSON
    baseline = {
        "week": 4,
        "date": date.today().isoformat(),
        "total_cases": m["total"],
        "total_passed": m["passed"],
        "accuracy": m["accuracy"],
        "total_cost_usd": m["total_cost_usd"],
        "total_latency_ms": m["total_latency_ms"],
        "per_agent": agent_stats,
    }

    baseline_path = Path("docs/eval_baseline_v1.json")
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(baseline, indent=2))
    print(f"Saved: {baseline_path}")

    # Coverage gaps (documented, not tested)
    coverage_gaps = [
        "Multi-language labels (Hindi, Marathi) — no i18n coverage",
        "Concurrent runs — race conditions untested",
        "Expired waiver scenarios — governance not exercised",
        "Malicious input (SQL injection, huge strings) — security not tested",
        "Partial-file corruption — recovery not tested",
        "Zero-byte files — edge case",
        "Real production data — synthetic + benchmark only",
    ]

    # Week 4 summary markdown
    summary_lines = [
        "# Week 4 Summary — Eval Framework",
        "",
        f"**Date**: {baseline['date']}  ",
        f"**Total cases**: {baseline['total_cases']}  ",
        f"**Pass rate**: {baseline['accuracy']:.1%}  ",
        f"**Total cost**: ${baseline['total_cost_usd']:.4f}  ",
        f"**Total latency**: {baseline['total_latency_ms']:.0f}ms  ",
        "",
        "## Per-Agent Results",
        "",
        "| Agent | Passed | Accuracy | Cost | Latency | Deterministic |",
        "|---|---|---|---|---|---|",
    ]
    for agent in ["guardian", "triage", "coa_drafter", "diagnostician", "explainer"]:
        s = agent_stats.get(agent, {})
        if not s:
            continue
        det = "✅ Yes" if s["deterministic"] else "Mixed (LLM)"
        summary_lines.append(
            f"| {agent} | {s['passed']}/{s['total']} | {s['accuracy']:.1%} | "
            f"${s['cost_usd']:.4f} | {s['latency_ms']:.0f}ms | {det} |"
        )

    summary_lines.extend([
        "",
        "## Architectural Contracts",
        "",
        "- **DiagnosisResult**: diagnosis OR failure (never silent None)",
        "- **DiagnosisFailure**: explicit reason enum + raw output + validation error",
        "- **GoldenCase**: extra='forbid' + per-agent allowed input keys (invalid rejected at load)",
        "- **RetryPolicy**: bounded (max 2 attempts, $0.001 budget cap)",
        "- **MappingEvidence**: fuzzy+approval requires approver+date",
        "",
        "## Coverage Gaps (documented, not tested)",
        "",
    ])
    for gap in coverage_gaps:
        summary_lines.append(f"- {gap}")

    summary_lines.extend([
        "",
        "## Baseline (for Week 5 comparison)",
        "",
        "When Week 5 security changes land, re-run eval and compare:",
        "",
        "```bash",
        "python dev/eval.py  # must stay 38/38",
        "```",
        "",
        "Any regression = breaking change. Any cost increase = performance regression.",
        "",
    ])

    summary_path = Path("docs/WEEK_4_SUMMARY.md")
    summary_path.write_text("\n".join(summary_lines))
    print(f"Saved: {summary_path}")

    print()
    print("=" * 60)
    print(f"WEEK 4 BASELINE LOCKED")
    print("=" * 60)
    print(f"  {m['passed']}/{m['total']} cases ({m['accuracy']:.1%})")
    print(f"  ${m['total_cost_usd']:.4f} cost")
    for agent, s in agent_stats.items():
        print(f"  {agent:<15} {s['passed']}/{s['total']}  ${s['cost_usd']:.4f}")


if __name__ == "__main__":
    main()
