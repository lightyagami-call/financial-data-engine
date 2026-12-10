"""Provider registry — the engine is not married to one LLM vendor.

Every provider here speaks the OpenAI-compatible chat API, so ONE client class
covers hosted vendors AND local models:

    openrouter · openai · anthropic (OpenAI-compat endpoint) · deepseek ·
    groq · together · ollama (local) · lmstudio (local) · custom (FDE_BASE_URL)

Selection (first match wins):  explicit args  >  env FDE_PROVIDER / FDE_MODEL /
FDE_BASE_URL / FDE_API_KEY  >  default (openrouter + deepseek alias).

Safety property (architecture, not prompt-engineering): LLM output never becomes
a number in the ledger. Agents emit templates + evidence; the engine substitutes
and verifies. So a weak/local model degrades *explanations*, not *data*.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    key_env: Optional[str]          # None => no key needed (local)
    local: bool = False


PROVIDERS: dict[str, ProviderSpec] = {
    "openrouter": ProviderSpec("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ProviderSpec("openai", "https://api.openai.com/v1", "OPENAI_API_KEY"),
    "anthropic": ProviderSpec("anthropic", "https://api.anthropic.com/v1/", "ANTHROPIC_API_KEY"),
    "deepseek": ProviderSpec("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "groq": ProviderSpec("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "together": ProviderSpec("together", "https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    "ollama": ProviderSpec("ollama", "http://localhost:11434/v1", None, local=True),
    "lmstudio": ProviderSpec("lmstudio", "http://localhost:1234/v1", None, local=True),
    "custom": ProviderSpec("custom", "", "FDE_API_KEY"),
}

# short aliases (OpenRouter model ids) — kept for backward compatibility
OPENROUTER_ALIASES = {
    "deepseek": "deepseek/deepseek-chat",
    "llama": "meta-llama/llama-3.3-70b-instruct",
    "gpt4mini": "openai/gpt-4o-mini",
    "qwen": "qwen/qwen-2.5-72b-instruct",
    "glm": "z-ai/glm-4.5",
    "claude": "anthropic/claude-sonnet-4.5",
}

# USD per 1M tokens. Unknown model => cost reported as 0.0 AND pricing_known=False (never invented).
PRICING = {
    "deepseek/deepseek-chat": {"in": 0.14, "out": 0.28},
    "meta-llama/llama-3.3-70b-instruct": {"in": 0.59, "out": 0.79},
    "openai/gpt-4o-mini": {"in": 0.15, "out": 0.60},
}


class ProviderConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class ResolvedProvider:
    spec: ProviderSpec
    base_url: str
    model: str
    api_key: str


def resolve(provider: Optional[str] = None, model: Optional[str] = None,
            base_url: Optional[str] = None, api_key: Optional[str] = None) -> ResolvedProvider:
    pname = (provider or os.getenv("FDE_PROVIDER") or "openrouter").lower()
    if pname not in PROVIDERS:
        raise ProviderConfigError(f"unknown provider {pname!r}; choose from {sorted(PROVIDERS)}")
    spec = PROVIDERS[pname]
    m = model or os.getenv("FDE_MODEL") or "deepseek"
    if pname == "openrouter":
        m = OPENROUTER_ALIASES.get(m, m)
    url = base_url or os.getenv("FDE_BASE_URL") or spec.base_url
    if not url:
        raise ProviderConfigError("custom provider needs FDE_BASE_URL (or base_url=)")
    if spec.key_env is None:
        key = api_key or "local"
    else:
        key = api_key or os.getenv("FDE_API_KEY") or os.getenv(spec.key_env) or ""
        if not key or key.endswith("YOUR-KEY-HERE"):
            raise ProviderConfigError(f"{spec.key_env} not set (provider={pname})")
    return ResolvedProvider(spec, url, m, key)
