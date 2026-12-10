"""LLM client — provider-agnostic, lazy, cost-tracked, fail-safe.

Construction NEVER needs a key or network: the SDK client is created on first
``chat()``. That is what lets deterministic paths (and 15 tests that used to need
OPENROUTER_API_KEY just to be instantiated) run offline.

    LLMClient()                                        # env FDE_PROVIDER/FDE_MODEL, else openrouter + deepseek
    LLMClient(model="deepseek")                        # legacy alias, unchanged
    LLMClient(provider="anthropic", model="claude-sonnet-4-5")
    LLMClient(provider="ollama", model="qwen2.5:14b")  # fully local, data never leaves the machine
"""
from __future__ import annotations

from typing import Optional

try:                                   # .env is a convenience, never a hard dependency
    from dotenv import load_dotenv
    load_dotenv()
except Exception:                      # pragma: no cover
    pass

from src.fde.ai.providers import PRICING, OPENROUTER_ALIASES, resolve, ProviderConfigError


class LLMClient:
    MODELS = {k: v for k, v in OPENROUTER_ALIASES.items() if k in ("deepseek", "llama", "gpt4mini")}
    PRICING = PRICING

    def __init__(self, model: Optional[str] = None, budget_usd: float = 4.0,
                 provider: Optional[str] = None, base_url: Optional[str] = None,
                 api_key: Optional[str] = None):
        self._req = dict(provider=provider, model=model, base_url=base_url, api_key=api_key)
        self._resolved = None
        self._client = None
        self.budget_usd = budget_usd
        self.spent_usd = 0.0
        # display-only; resolving the real model id needs no secret
        try:
            from src.fde.ai.providers import PROVIDERS
            import os
            p = (provider or os.getenv("FDE_PROVIDER") or "openrouter").lower()
            m = model or os.getenv("FDE_MODEL") or "deepseek"
            self.model = OPENROUTER_ALIASES.get(m, m) if p == "openrouter" else m
        except Exception:               # pragma: no cover
            self.model = model

    # -- lazy -----------------------------------------------------------
    def _ensure(self):
        if self._client is None:
            from openai import OpenAI
            self._resolved = resolve(**self._req)      # raises ProviderConfigError if no key
            self.model = self._resolved.model
            self._client = OpenAI(api_key=self._resolved.api_key, base_url=self._resolved.base_url)
        return self._client

    @property
    def client(self):                   # backward-compat attribute
        return self._ensure()

    # -- API ------------------------------------------------------------
    def chat(self, system: str, user: str, max_tokens: int = 500) -> dict:
        if self.spent_usd >= self.budget_usd:
            raise RuntimeError(f"Budget exceeded: ${self.spent_usd:.4f}")
        client = self._ensure()
        resp = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=max_tokens,
            temperature=0.0,
        )
        content = resp.choices[0].message.content
        usage = getattr(resp, "usage", None)
        t_in = getattr(usage, "prompt_tokens", 0) or 0
        t_out = getattr(usage, "completion_tokens", 0) or 0
        price = self.PRICING.get(self.model)
        cost = ((t_in * price["in"] + t_out * price["out"]) / 1_000_000) if price else 0.0
        self.spent_usd += cost
        return {
            "content": content, "tokens_in": t_in, "tokens_out": t_out,
            "cost_usd": cost, "pricing_known": price is not None,
            "total_spent": self.spent_usd,
        }


class ReplayLLM:
    """Deterministic stand-in for tests/demos: returns canned replies in order."""
    model = "replay"

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls: list[tuple[str, str]] = []
        self.spent_usd = 0.0

    def chat(self, system: str, user: str, max_tokens: int = 500) -> dict:
        self.calls.append((system, user))
        content = self._replies.pop(0) if self._replies else "{}"
        return {"content": content, "tokens_in": 0, "tokens_out": 0,
                "cost_usd": 0.0, "pricing_known": True, "total_spent": 0.0}
