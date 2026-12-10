"""Multi-agent debate — Critic reviews, Judge decides, Budget enforces."""
import json
import re
import time
from pathlib import Path

from src.fde.ai.debate_models import (
    DebateResult, DebateTrigger, DebateBudget,
    CriticReview, CriticConcern, JudgeVerdict,
)
from src.fde.ai.diagnosis_models import Diagnosis, DiagnosisFailure
from src.fde.ai.diagnostician import Diagnostician
from src.fde.ai.guardian import GuardianVerdict, CheckStatus
from src.fde.ai.llm_client import LLMClient


CRITIC_PROMPT = """You are a skeptical auditor reviewing a colleague's diagnosis.

Given:
- A financial data check failure
- A proposed diagnosis with evidence

Your job: find flaws, weak evidence, or alternative explanations.

Output ONLY valid JSON:
{
  "proposer_diagnosis_summary": "one-sentence summary of what was proposed",
  "concerns": [
    {"severity": "minor|major|critical", "concern": "10-300 chars", "evidence": "5-300 chars"}
  ],
  "overall_assessment": "sound|questionable|flawed",
  "confidence": 0.0-1.0
}
"""

JUDGE_PROMPT = """You are a senior reviewer deciding between a diagnosis and its critique.

Given:
- Proposer's diagnosis
- Critic's concerns

Decide: accept proposer, revise diagnosis, or reject all.

Output ONLY valid JSON:
{
  "decision": "accept_proposer|revise|reject_all",
  "reasoning": "20-600 chars",
  "confidence": 0.0-1.0
}
"""


def should_debate(
    verdict: GuardianVerdict,
    proposer_diagnosis: Diagnosis | None,
    proposer_failure: DiagnosisFailure | None,
    low_confidence_threshold: float = 0.7,
) -> tuple[bool, DebateTrigger | None]:
    """Determine if debate is warranted."""
    # Trigger 1: unresolved failure (no diagnosis)
    if proposer_failure is not None:
        return True, "unresolved_failure"

    if proposer_diagnosis is None:
        return True, "unresolved_failure"

    # Trigger 2: low confidence
    if proposer_diagnosis.confidence < low_confidence_threshold:
        return True, "low_confidence"

    # Trigger 3: identity failure (A=L+E type)
    failed_check = next(
        (c for c in verdict.checks if c.status == CheckStatus.FAIL), None,
    )
    if failed_check and failed_check.name in ("A=L+E", "CF Math"):
        return True, "identity_failure"

    return False, None


class DebateAgent:
    """Orchestrates Critic + Judge with budget enforcement."""

    def __init__(
        self,
        llm: LLMClient | None = None,
        budget: DebateBudget | None = None,
    ):
        self.llm = llm or LLMClient()
        self.budget = budget or DebateBudget()
        self._cumulative_spend = 0.0

    def debate(
        self,
        verdict: GuardianVerdict,
        proposer_result,  # DiagnosisResult
        low_conf_threshold: float = 0.7,
    ) -> DebateResult:
        start = time.perf_counter()

        # Step 1: Should we debate?
        proposer_diag = proposer_result.diagnosis
        proposer_fail = proposer_result.failure
        triggered, reason = should_debate(
            verdict, proposer_diag, proposer_fail, low_conf_threshold,
        )

        result = DebateResult(
            triggered=triggered,
            trigger_reason=reason,
            proposer=proposer_diag,
            proposer_cost_usd=proposer_result.total_cost_usd,
            total_cost_usd=proposer_result.total_cost_usd,
            final_diagnosis=proposer_diag,  # default = proposer
        )

        if not triggered:
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        # Budget pre-check
        if self._cumulative_spend + self.budget.per_debate_cap_usd > self.budget.per_run_cap_usd:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        # Step 2: Critic
        critic_prompt = self._build_critic_prompt(verdict, proposer_diag, proposer_fail)
        try:
            critic_result = self.llm.chat(
                system=CRITIC_PROMPT, user=critic_prompt, max_tokens=600,
            )
            result.critic_cost_usd = critic_result["cost_usd"]
            result.total_cost_usd += critic_result["cost_usd"]
        except Exception:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        critic_data = self._parse_json(critic_result["content"])
        if critic_data is None:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        try:
            result.critic = CriticReview(**critic_data)
        except Exception:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        # Timeout check
        elapsed = time.perf_counter() - start
        if elapsed > self.budget.timeout_seconds:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(elapsed, 2)
            return result

        # Budget check
        if result.total_cost_usd > self.budget.per_debate_cap_usd:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        # Step 3: Judge
        judge_prompt = self._build_judge_prompt(proposer_diag, proposer_fail, result.critic)
        try:
            judge_result = self.llm.chat(
                system=JUDGE_PROMPT, user=judge_prompt, max_tokens=400,
            )
            result.judge_cost_usd = judge_result["cost_usd"]
            result.total_cost_usd += judge_result["cost_usd"]
        except Exception:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        judge_data = self._parse_json(judge_result["content"])
        if judge_data is None:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        try:
            result.judge = JudgeVerdict(**judge_data)
        except Exception:
            result.fallback_to_single_agent = True
            result.elapsed_seconds = round(time.perf_counter() - start, 2)
            return result

        # Apply judge decision
        if result.judge.decision == "accept_proposer":
            result.final_diagnosis = proposer_diag
        elif result.judge.decision == "reject_all":
            result.final_diagnosis = None
        else:  # revise — keep proposer for now (revise logic future)
            result.final_diagnosis = proposer_diag

        self._cumulative_spend += result.total_cost_usd - proposer_result.total_cost_usd
        result.elapsed_seconds = round(time.perf_counter() - start, 2)
        return result

    def _build_critic_prompt(self, verdict, proposer_diag, proposer_fail) -> str:
        failed = next((c for c in verdict.checks if c.status == CheckStatus.FAIL), None)
        parts = [f"FAILED CHECK: {failed.name if failed else 'unknown'}"]
        parts.append(f"DETAIL: {failed.detail if failed else 'N/A'}")
        if proposer_diag:
            parts.append(f"PROPOSED DIAGNOSIS:")
            parts.append(f"  root_cause: {proposer_diag.root_cause}")
            parts.append(f"  confidence: {proposer_diag.confidence}")
            parts.append(f"  evidence count: {len(proposer_diag.evidence)}")
            for ev in proposer_diag.evidence[:3]:
                parts.append(f"    - {ev.claim[:100]}")
        else:
            parts.append(f"PROPOSER: no diagnosis (reason: {proposer_fail.reason if proposer_fail else 'unknown'})")
        return "\n".join(parts)

    def _build_judge_prompt(self, proposer_diag, proposer_fail, critic) -> str:
        parts = []
        if proposer_diag:
            parts.append(f"PROPOSER: {proposer_diag.root_cause[:200]} (conf={proposer_diag.confidence})")
        else:
            parts.append(f"PROPOSER: no diagnosis")
        parts.append(f"CRITIC: {critic.overall_assessment} (conf={critic.confidence})")
        for c in critic.concerns[:3]:
            parts.append(f"  [{c.severity}] {c.concern[:100]}")
        return "\n".join(parts)

    def _parse_json(self, content: str) -> dict | None:
        content = content.strip()
        content = re.sub(r"^```json\s*", "", content)
        content = re.sub(r"^```\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return None
