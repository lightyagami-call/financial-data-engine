"""Aggregate CaseResults into per-agent metrics."""
from src.fde.ai.eval.case import CaseResult


def aggregate(results: list[CaseResult]) -> dict:
    if not results:
        return {"total": 0, "passed": 0, "failed": 0, "accuracy": 0.0, "by_agent": {}}

    by_agent: dict[str, list[CaseResult]] = {}
    for r in results:
        by_agent.setdefault(r.agent, []).append(r)

    agent_stats = {}
    for agent, rs in by_agent.items():
        p = sum(1 for r in rs if r.passed)
        agent_stats[agent] = {
            "passed": p,
            "total": len(rs),
            "accuracy": round(p / len(rs), 3) if rs else 0.0,
        }

    passed = sum(1 for r in results if r.passed)
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "accuracy": round(passed / len(results), 3),
        "by_agent": agent_stats,
        "total_cost_usd": round(sum(r.cost_usd for r in results), 6),
        "total_latency_ms": round(sum(r.latency_ms for r in results), 2),
    }
