"""Confidence computation — pure function. NO LLM. NO side effects.

Consumers: process_explainer, diagnostician, triage, any future agent.

Rules are centralized here so:
1. All agents use same scoring logic
2. Changing rules doesn't require touching agents
3. Confidence is deterministic + testable
"""
import re
from dataclasses import dataclass


@dataclass
class ConfidenceInputs:
    """All inputs confidence needs. No implicit state."""
    factsheet_scope: str              # "single_period" | "aggregate" | "unknown"
    quarantine_count: int
    val_placeholders_cited: list[str] # e.g. ["val_cf_op", "val_cf_net"]
    section_titles: list[str]         # e.g. ["Financial Summary", "Data Quality"]
    narrative_length: int             # chars, for brevity penalty


def compute(inp: ConfidenceInputs) -> tuple[float, list[str]]:
    """
    Returns (score, reasons). Score in [0.0, 1.0].
    Reasons list explains deductions — auditable.
    """
    reasons: list[str] = []

    # === Fatal: aggregate factsheet ===
    if inp.factsheet_scope == "aggregate":
        return 0.0, ["factsheet_scope=aggregate — CFO narrative requires single period"]
    if inp.factsheet_scope == "unknown":
        return 0.0, ["factsheet_scope=unknown — cannot trust"]

    score = 1.0

    # === Financial content requirement ===
    n_val = len(inp.val_placeholders_cited)
    if n_val == 0:
        score -= 0.5
        reasons.append("no val_* placeholders cited — CFO narrative without dollars")
    elif n_val < 3:
        score -= 0.2
        reasons.append(f"only {n_val} financial facts cited (need 3+)")

    # === Quarantine ===
    if inp.quarantine_count > 0:
        penalty = min(0.05 * inp.quarantine_count, 0.3)
        score -= penalty
        reasons.append(f"{inp.quarantine_count} quarantined rows (penalty {penalty:.2f})")

    # === Mandatory sections ===
    mandatory = {"Financial Summary", "Data Quality"}
    missing = mandatory - set(inp.section_titles)
    if missing:
        score -= 0.15 * len(missing)
        reasons.append(f"missing sections: {sorted(missing)}")

    # === Brevity ===
    if inp.narrative_length < 200:
        score -= 0.1
        reasons.append("narrative too short — likely incomplete")

    # Cap at 0.95: no narrative is 100% (LLM wording choices carry small risk)
    # 1.0 reserved for purely deterministic outputs (e.g., Guardian PASS)
    return max(0.0, min(0.95, round(score, 2))), reasons


def from_narrative(factsheet_scope: str, quarantine_count: int, narrative) -> tuple[float, list[str]]:
    """Convenience: extract inputs from an ExplainerNarrative object."""
    all_text = narrative.headline_template + " " + " ".join(
        s.body_template for s in narrative.sections
    )
    val_placeholders = sorted(set(re.findall(r"\{(val_[a-z0-9_]+)\}", all_text)))
    return compute(ConfidenceInputs(
        factsheet_scope=factsheet_scope,
        quarantine_count=quarantine_count,
        val_placeholders_cited=val_placeholders,
        section_titles=[s.title for s in narrative.sections],
        narrative_length=len(all_text),
    ))
