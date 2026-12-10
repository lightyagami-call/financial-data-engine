"""Markdown report generator for eval results."""
from pathlib import Path

from src.fde.ai.eval.case import CaseResult
from src.fde.ai.eval.metrics import aggregate


def render_report(results: list[CaseResult], out_path: Path) -> Path:
    m = aggregate(results)
    lines = [
        "# Eval Report",
        "",
        f"**Total cases**: {m['total']}  ",
        f"**Passed**: {m['passed']}  ",
        f"**Failed**: {m['failed']}  ",
        f"**Accuracy**: {m['accuracy']:.1%}  ",
        f"**Cost**: ${m['total_cost_usd']:.4f}  ",
        f"**Latency**: {m['total_latency_ms']:.0f}ms  ",
        "",
        "## Per-agent",
        "",
        "| Agent | Passed | Total | Accuracy |",
        "|---|---|---|---|",
    ]
    for agent, stats in m["by_agent"].items():
        lines.append(f"| {agent} | {stats['passed']} | {stats['total']} | {stats['accuracy']:.1%} |")

    failed = [r for r in results if not r.passed]
    if failed:
        lines.extend(["", "## Failures", ""])
        for r in failed:
            lines.append(f"- **{r.case_id}**: {r.reason}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines))
    return out_path
