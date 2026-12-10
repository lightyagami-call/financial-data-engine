"""LLM provider configuration — documented choice with no-training guarantee."""
from dataclasses import dataclass


@dataclass
class ProviderConfig:
    name: str
    base_url: str
    region: str
    no_training_clause: bool
    soc2_certified: bool
    gdpr_ready: bool


# Current: DeepSeek via OpenRouter (dev only, no-training TBD)
CURRENT_PROVIDER = ProviderConfig(
    name="deepseek-via-openrouter",
    base_url="https://openrouter.ai/api/v1",
    region="global",
    no_training_clause=False,   # ⚠ dev only
    soc2_certified=False,
    gdpr_ready=False,
)

# Recommended for production
PROD_PROVIDERS = {
    "azure_eu": ProviderConfig(
        name="azure-openai-eu",
        base_url="https://<region>.api.cognitive.microsoft.com/",
        region="eu-west",
        no_training_clause=True,
        soc2_certified=True,
        gdpr_ready=True,
    ),
    "anthropic_us": ProviderConfig(
        name="anthropic-claude-us",
        base_url="https://api.anthropic.com/",
        region="us",
        no_training_clause=True,
        soc2_certified=True,
        gdpr_ready=True,
    ),
}


def get_provider(name: str = "current") -> ProviderConfig:
    if name == "current":
        return CURRENT_PROVIDER
    return PROD_PROVIDERS[name]
