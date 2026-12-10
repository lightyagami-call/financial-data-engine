"""GoldenCase schema — input keys validated at load time. Unknown = rejected."""
from typing import Literal
from pydantic import BaseModel, Field, model_validator


AgentName = Literal["guardian", "diagnostician", "coa_drafter", "triage", "explainer"]


# Per-agent allowed input keys — anything else is rejected at load
ALLOWED_INPUT_KEYS: dict[str, set[str]] = {
    "guardian": {"check_type", "section_map", "ledger_rows"},
    "triage": {"quarantine_rows", "trace_events", "coa_path"},
    "coa_drafter": {"labels", "coa_path"},
    "diagnostician": {"check_type", "section_map", "ledger_rows"},
    "explainer": {
        "factsheet_scope", "gate", "entity", "period",
        "row_count", "mock_llm_response", "empty_dir",
    },
}


class GoldenCase(BaseModel):
    case_id: str = Field(..., min_length=1)
    agent: AgentName
    description: str = ""
    category: Literal["typical", "edge_case", "known_failure", "refusal"] = "typical"
    input: dict
    expected: dict
    tolerance: dict = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def validate_input_keys(self):
        allowed = ALLOWED_INPUT_KEYS.get(self.agent, set())
        invalid = set(self.input.keys()) - allowed
        if invalid:
            raise ValueError(
                f"Invalid input keys for agent '{self.agent}': {sorted(invalid)}. "
                f"Allowed: {sorted(allowed)}"
            )
        return self


class CaseResult(BaseModel):
    case_id: str
    agent: AgentName
    passed: bool
    reason: str = ""
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    actual_output: dict = Field(default_factory=dict)
