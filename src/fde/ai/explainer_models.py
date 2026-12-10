"""Process Explainer schema — placeholder-based anti-hallucination."""
from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator


class ExplainerFact(BaseModel):
    """One verified fact. LLM can only reference by fact_id."""
    fact_id: str = Field(..., min_length=1, max_length=50, pattern=r"^[a-z_][a-z0-9_]*$")
    display_value: str = Field(..., min_length=1, max_length=100)  # what appears in output
    source: Literal["trace", "manifest", "factsheet", "quarantine"]
    category: Literal["number", "text", "path", "stage", "duration", "status"]


class ExplainerContext(BaseModel):
    """Facts available to LLM. Built deterministically from files."""
    run_id: str
    facts: dict[str, ExplainerFact]
    stage_names: list[str]

    @model_validator(mode="after")
    def unique_facts(self):
        ids = list(self.facts.keys())
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate fact_ids")
        return self


class ExplainerSection(BaseModel):
    title: str = Field(..., min_length=1, max_length=100)
    body_template: str = Field(..., min_length=1)  # contains {fact_id} placeholders
    fact_ids_cited: list[str] = Field(..., min_length=0)


class ExplainerNarrative(BaseModel):
    """What LLM produces. Body contains placeholders, not numbers."""
    headline_template: str = Field(..., min_length=5, max_length=200)
    sections: list[ExplainerSection] = Field(..., min_length=1, max_length=10)
    confidence: float = Field(..., ge=0.0, le=1.0)
    cannot_determine: bool = False

    @model_validator(mode="after")
    def no_bare_numbers(self):
        """
        Anti-hallucination: LLM must NOT write raw numbers in templates.
        Only placeholders like {op_cf} or {row_count} allowed.
        """
        import re
        # Strip placeholders first
        combined = self.headline_template + " " + " ".join(s.body_template for s in self.sections)
        stripped = re.sub(r"\{[a-z_][a-z0-9_]*\}", "", combined)
        # Any remaining digit is suspicious (allow years like 2024, and list indices)
        # Allow years: "2024", "FY2024", "FY2024 report"
        without_years = re.sub(r"(?:FY)?\s*(?:19|20)\d{2}", "", stripped)
        # Allow stage numbers (Stage 1, Stage 2) — but flag others
        without_stage = re.sub(r"[Ss]tage\s+\d+", "", without_years)
        bare_numbers = re.findall(r"\d+", without_stage)
        if bare_numbers:
            raise ValueError(
                f"Anti-hallucination: bare numbers found (must use placeholders): {bare_numbers[:5]}"
            )
        return self
