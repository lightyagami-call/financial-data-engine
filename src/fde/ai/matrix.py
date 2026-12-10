"""Model compatibility matrix — same golden cases, any provider/model, honest results.

The engine's safety property is architectural (LLM output never becomes a ledger number), so a weaker model should
degrade *explanations*, not *data*. This module measures that claim instead of asserting it.

    python -m src.fde matrix openrouter:deepseek anthropic:claude-sonnet-4-5 ollama:qwen2.5:14b

A spec that cannot be reached (no key / server down) is reported `not_run` with the reason — never silently skipped
and never counted as a pass.
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Optional

from src.fde.ai.providers import ProviderConfigError


@contextmanager
def _env(provider: str, model: str, base_url: Optional[str] = None):
    keys = ("FDE_PROVIDER", "FDE_MODEL", "FDE_BASE_URL")
    old = {k: os.environ.get(k) for k in keys}
    os.environ["FDE_PROVIDER"], os.environ["FDE_MODEL"] = provider, model
    if base_url:
        os.environ["FDE_BASE_URL"] = base_url
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def parse_spec(spec: str) -> tuple[str, str]:
    provider, _, model = spec.partition(":")
    if not model:
        raise ValueError(f"spec must be provider:model, got {spec!r}")
    return provider, model


def probe(provider: str, model: str) -> tuple[bool, str]:
    from src.fde.ai.llm_client import LLMClient
    try:
        out = LLMClient(provider=provider, model=model).chat("Reply with the single word OK.", "ping", max_tokens=8)
        return True, (out["content"] or "")[:40]
    except ProviderConfigError as e:
        return False, f"no credentials: {e}"
    except Exception as e:                                      # network, auth, model not found ...
        return False, f"unreachable: {type(e).__name__}: {str(e)[:100]}"


def load_cases(golden_dir, agents: Optional[list] = None):
    from src.fde.ai.eval.case import GoldenCase
    cases = []
    for f in sorted(Path(golden_dir).glob("*.json")):
        data = json.loads(f.read_text())
        for item in (data if isinstance(data, list) else [data]):
            c = GoldenCase(**item)
            if not agents or c.agent in agents:
                cases.append(c)
    return cases


def run_matrix(specs: list[str], golden_dir="golden_cases", agents: Optional[list] = None,
               run_case_fn: Optional[Callable] = None, base_url: Optional[str] = None) -> list[dict]:
    from src.fde.ai.eval.metrics import aggregate
    if run_case_fn is None:
        from src.fde.ai.eval.runner import run_case as run_case_fn
    cases = load_cases(golden_dir, agents)
    out = []
    for spec in specs:
        provider, model = parse_spec(spec)
        with _env(provider, model, base_url):
            ok, detail = probe(provider, model)
            if not ok:
                out.append({"spec": spec, "status": "not_run", "reason": detail}); continue
            t0 = time.perf_counter()
            results = [run_case_fn(c) for c in cases]
            m = aggregate(results)
            out.append({"spec": spec, "status": "ran", "passed": m["passed"], "total": m["total"],
                        "accuracy": round(m["accuracy"], 4), "cost_usd": round(m["total_cost_usd"], 5),
                        "wall_s": round(time.perf_counter() - t0, 1), "by_agent": m["by_agent"],
                        "failures": [r.case_id for r in results if not r.passed]})
    return out


def render_markdown(rows: list[dict]) -> str:
    agents = sorted({a for r in rows if r["status"] == "ran" for a in r["by_agent"]})
    L = ["# Model compatibility matrix", "",
         "Same golden cases, each provider/model. `not_run` means it could not be reached — it is **not** a pass.", "",
         "| provider:model | status | overall | cost | " + " | ".join(agents) + " |",
         "|---|---|---|---|" + "---|" * len(agents)]
    for r in rows:
        if r["status"] != "ran":
            L.append(f"| {r['spec']} | not_run | — | — | " + " | ".join("—" for _ in agents) + f" |  <!-- {r['reason']} -->")
            continue
        cells = [f"{r['by_agent'].get(a, {}).get('passed', 0)}/{r['by_agent'].get(a, {}).get('total', 0)}" for a in agents]
        L.append(f"| {r['spec']} | ran | {r['passed']}/{r['total']} ({r['accuracy']:.0%}) | ${r['cost_usd']} | " + " | ".join(cells) + " |")
    return "\n".join(L) + "\n"
