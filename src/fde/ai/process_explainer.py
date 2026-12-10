"""Process Explainer — LLM narrates with placeholder substitution.

Architecture:
- Refusal guard: aggregate factsheet → refuse (never produce wrong numbers)
- LLM: generates placeholder templates only
- Verification: placeholders must cite real facts
- Substitution: engine inserts values
- Confidence: from confidence.py (NOT from LLM)

This separation ensures:
1. LLM cannot inject numbers
2. Confidence is deterministic
3. Aggregate facts are refused at boundary
"""
import json
import re
from pathlib import Path

from src.fde.ai.explainer_models import ExplainerContext, ExplainerNarrative
from src.fde.ai.llm_client import LLMClient
from src.fde.ai.confidence import from_narrative as compute_confidence


SYSTEM_PROMPT = """You are a financial analyst writing a CFO-facing memo about a data run.

CRITICAL RULES:
1. NEVER write any number directly. Use {fact_id} placeholders only.
2. Only use fact_ids provided in FACTS. Do NOT invent stages or facts.
3. Prioritize FINANCIAL content (factsheet values like val_cf_op, val_cf_net)
   over technical pipeline details. The reader cares about dollars, not milliseconds.
4. NEVER use the word "unknown" in prose. If a fact is missing, omit the
   sentence rather than saying "unknown X". The word signals incomplete output.
5. Output valid JSON matching the schema.

MANDATORY SECTIONS:
1. "Headline" — one-line summary with {gate_status}, {entity}, {period}
2. "Financial Summary" — cite val_* facts (Operating CF, Net Change, End Cash)
3. "Data Quality" — mention {quarantine_count}, {count_detail}, {provenance}
4. "Pipeline Notes" — brief mention of {n_stages}, {total_duration_ms}

Output JSON schema:
{
  "headline_template": "one-line summary with {placeholders}",
  "sections": [
    {
      "title": "Section title",
      "body_template": "narrative with {fact_id} placeholders",
      "fact_ids_cited": ["fact_id1", "fact_id2"]
    }
  ],
  "confidence": 0.0-1.0,
  "cannot_determine": true|false
}
"""


class ProcessExplainer:
    """LLM narrates. Engine substitutes numbers. Confidence computed separately."""

    def __init__(self, llm=None, safe_mode: bool = False):
        import os
        safe_mode = safe_mode or os.getenv("FDE_SAFE_MODE") == "1"
        if llm is None:
            base = LLMClient()
        else:
            base = llm
        if safe_mode:
            from src.fde.ai.security.safe_llm_client import SafeLLMClient
            from src.fde.ai.security.redaction import Redactor
            from src.fde.ai.security.audit_log import AuditLog
            from pathlib import Path as _P
            if not isinstance(base, SafeLLMClient):
                base = SafeLLMClient(
                    inner=base, redactor=Redactor(),
                    audit_log=AuditLog(_P("outputs/_audit/llm_calls.jsonl")),
                )
        self.llm = base

    # ─────────────────────────────────────────────────────────────
    # Public entry
    # ─────────────────────────────────────────────────────────────

    def explain(self, run_id: str, out_dir: Path) -> dict:
        out_dir = Path(out_dir)

        from src.fde.ai.explainer_context import build_context
        ctx = build_context(run_id, out_dir)

        if not ctx.facts:
            return self._empty_response(run_id)

        # ─── Architectural guard: aggregate factsheet → refuse ───
        fs_scope, quarantine_count = self._read_factsheet_scope(out_dir)
        if fs_scope == "aggregate":
            return self._refuse_aggregate(run_id, out_dir)

        # ─── LLM narrates ───
        user_prompt = self._build_user_prompt(ctx)
        try:
            from src.fde.ai.security.safe_llm_client import SafeLLMClient
            chat_kwargs = {
                "system": SYSTEM_PROMPT, "user": user_prompt, "max_tokens": 1500,
            }
            if isinstance(self.llm, SafeLLMClient):
                entity_fact = ctx.facts.get("entity")
                if entity_fact:
                    chat_kwargs["redact_entities"] = [entity_fact.display_value]
                chat_kwargs["redact_run_ids"] = [run_id]
            result = self.llm.chat(**chat_kwargs)
        except Exception as e:
            return self._fallback(run_id, ctx, f"LLM failed: {str(e)[:100]}")

        # ─── Parse JSON ───
        content = self._strip_fences(result["content"])
        try:
            data = json.loads(content)
            narrative = ExplainerNarrative(**data)
        except Exception as e:
            return self._fallback(run_id, ctx, f"Parse/schema: {str(e)[:100]}")

        # ─── Verify placeholders reference real facts ───
        verification = self._verify_placeholders(narrative, ctx)
        if not verification["passed"]:
            return self._fallback(run_id, ctx, f"Verify: {verification['reason']}")

        # ─── Verify no uncertainty prose (same pattern as bare-numbers) ───
        uncertainty = self._verify_no_uncertainty(narrative)
        if not uncertainty["passed"]:
            return self._fallback(run_id, ctx, uncertainty["reason"])

        # ─── Substitute values ───
        narrative_md = self._substitute(narrative, ctx)

        # ─── Confidence: engine-computed (LLM opinion ignored for trust) ───
        conf_score, conf_reasons = compute_confidence(
            factsheet_scope=fs_scope,
            quarantine_count=quarantine_count,
            narrative=narrative,
        )

        return {
            "narrative_md": narrative_md,
            "confidence": conf_score,
            "confidence_reasons": conf_reasons,
            "llm_reported_confidence": narrative.confidence,
            "verified": True,
            "facts_used": verification["facts_used"],
            "llm_cost_usd": result["cost_usd"],
            "fallback": False,
        }

    # ─────────────────────────────────────────────────────────────
    # Architectural guards
    # ─────────────────────────────────────────────────────────────

    def _read_factsheet_scope(self, out_dir: Path) -> tuple[str, int]:
        """Returns (scope, quarantine_count). Unknown if file missing/old format."""
        fs_path = out_dir / "factsheet.json"
        if not fs_path.exists():
            return "unknown", 0
        try:
            fs = json.loads(fs_path.read_text())
            return fs.get("scope", "unknown"), fs.get("quarantine_count", 0)
        except Exception:
            return "unknown", 0

    def _refuse_aggregate(self, run_id: str, out_dir: Path) -> dict:
        fs = json.loads((out_dir / "factsheet.json").read_text())
        periods = fs.get("periods_included", [])
        span = f"{periods[0]} to {periods[-1]}" if periods else "unknown"
        reason = (
            f"FactSheet is aggregate across {len(periods)} periods ({span}). "
            f"CFO narrative requires single-period data. Aggregate numbers "
            f"would misrepresent multi-year totals as a single year. "
            f"Fix: regenerate FactSheet with period=<specific> in factsheet.py."
        )
        return {
            "narrative_md": (
                f"# Cannot Generate CFO Narrative: {run_id}\n\n"
                f"**Refused for correctness.**\n\n"
                f"Reason: {reason}\n\n"
                f"**This is not a bug** — the system refuses to output numbers "
                f"that would mislead. A wrong dollar amount is worse than no amount."
            ),
            "confidence": 0.0,
            "confidence_reasons": ["factsheet_scope=aggregate"],
            "verified": True,
            "facts_used": [],
            "fallback": True,
            "refused": True,
            "refusal_reason": reason,
        }

    # ─────────────────────────────────────────────────────────────
    # LLM integration
    # ─────────────────────────────────────────────────────────────

    def _build_user_prompt(self, ctx: ExplainerContext) -> str:
        facts_text = "\n".join(
            f"- {{{fid}}}: {fact.display_value} "
            f"(source={fact.source}, category={fact.category})"
            for fid, fact in ctx.facts.items()
        )
        return (
            f"RUN: {ctx.run_id}\n"
            f"STAGE_NAMES (only these are valid): {ctx.stage_names}\n\n"
            f"FACTS (use ONLY these with placeholders):\n{facts_text}\n\n"
            f"Write narrative explaining the run. Prioritize val_* financial facts."
        )

    def _strip_fences(self, content: str) -> str:
        content = content.strip()
        content = re.sub(r"^```json\s*", "", content)
        content = re.sub(r"^```\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
        return content

    def _verify_placeholders(
        self, narrative: ExplainerNarrative, ctx: ExplainerContext,
    ) -> dict:
        placeholders = set()
        for section in narrative.sections:
            for m in re.finditer(r"\{([a-z_][a-z0-9_]*)\}", section.body_template):
                placeholders.add(m.group(1))
        for m in re.finditer(r"\{([a-z_][a-z0-9_]*)\}", narrative.headline_template):
            placeholders.add(m.group(1))

        invalid = placeholders - set(ctx.facts.keys())
        if invalid:
            return {
                "passed": False,
                "reason": f"unknown fact_ids: {sorted(invalid)[:5]}",
                "facts_used": list(placeholders),
            }
        return {"passed": True, "facts_used": sorted(placeholders)}

    def _verify_no_uncertainty(self, narrative: ExplainerNarrative) -> dict:
        """
        Same pattern as bare-numbers check: verify output, don't trust LLM.
        If LLM writes uncertainty words as prose, it signals incomplete data.
        Facts values (in substitutes) not checked here — those are trusted.
        """
        # Only check templates (before substitution) — placeholders like {entity}
        # are fine; bare words like "unknown" are LLM prose uncertainty.
        combined = (
            narrative.headline_template
            + " "
            + " ".join(sec.body_template for sec in narrative.sections)
        ).lower()

        UNCERTAINTY_WORDS = ["unknown", "unclear", "not available", "tbd", "n/a"]
        found = [w for w in UNCERTAINTY_WORDS if w in combined]
        if found:
            return {
                "passed": False,
                "reason": f"uncertainty words in template: {found}",
            }
        return {"passed": True, "reason": ""}

    def _substitute(
        self, narrative: ExplainerNarrative, ctx: ExplainerContext,
    ) -> str:
        def sub(text: str) -> str:
            return re.sub(
                r"\{([a-z_][a-z0-9_]*)\}",
                lambda m: ctx.facts[m.group(1)].display_value
                if m.group(1) in ctx.facts else m.group(0),
                text,
            )

        lines = [f"# {sub(narrative.headline_template)}", ""]
        for section in narrative.sections:
            lines.append(f"## {section.title}")
            lines.append("")
            lines.append(sub(section.body_template))
            lines.append("")
        return "\n".join(lines)

    # ─────────────────────────────────────────────────────────────
    # Fallbacks (no LLM, no fabrication)
    # ─────────────────────────────────────────────────────────────

    def _empty_response(self, run_id: str) -> dict:
        return {
            "narrative_md": f"# {run_id}\n\nNo artifacts found. Cannot explain.",
            "confidence": 0.0,
            "confidence_reasons": ["no artifacts"],
            "verified": True,
            "facts_used": [],
            "fallback": True,
        }

    def _fallback(
        self, run_id: str, ctx: ExplainerContext, reason: str,
    ) -> dict:
        """Deterministic summary when LLM fails or verification rejects."""
        gate = ctx.facts.get("gate_status")
        n_stages = ctx.facts.get("n_stages")
        duration = ctx.facts.get("total_duration_ms")
        entity = ctx.facts.get("entity")

        # Cleaner headline: use entity + gate if available
        headline_parts = []
        if entity:
            headline_parts.append(entity.display_value)
        if gate:
            headline_parts.append(f"({gate.display_value})")
        headline = " ".join(headline_parts) if headline_parts else run_id

        lines = [
            f"# {headline}",
            "",
            f"_LLM narration unavailable: {reason[:100]}_",
            "",
            "## Summary",
            "",
        ]
        if entity:
            lines.append(f"- Entity: **{entity.display_value}**")
        if gate:
            lines.append(f"- Gate: **{gate.display_value}**")
        if n_stages:
            lines.append(f"- Stages: {n_stages.display_value}")
        if duration:
            lines.append(f"- Duration: {duration.display_value}")

        return {
            "narrative_md": "\n".join(lines),
            "confidence": 0.2,
            "confidence_reasons": [reason],
            "verified": True,
            "facts_used": [],
            "fallback": True,
        }
