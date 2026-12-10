"""Diagnostician — LLM proposes, engine verifies, retry bounded, failure explicit."""
import json
import re
from pathlib import Path

from src.fde.ai.diagnosis_models import (
    Diagnosis, DiagnosisResult, DiagnosisFailure, DiagnosisAttempt,
    Evidence, RetryPolicy,
)
from src.fde.ai.guardian import GuardianVerdict, CheckStatus
from src.fde.ai.llm_client import LLMClient


SYSTEM_PROMPT = """You are a financial data quality diagnostician.

Output ONLY valid JSON matching the Diagnosis schema. No prose.

Schema:
{
  "failure": "string 5-200 chars",
  "root_cause": "string 10-500 chars",
  "evidence": [{"claim": "5-300 chars", "source": "factsheet|trace|coa|source_file", "value": "1-200 chars"}],
  "suggested_fix": "10-500 chars",
  "confidence": 0.0-1.0,
  "cannot_determine": true|false
}

Rules:
- Every evidence item must cite specific values.
- Never calculate new numbers — only cite what is given.
- If you cannot determine the cause, set cannot_determine=true and confidence<=0.5.
"""

STRICT_SYSTEM_PROMPT = """RETURN ONLY VALID JSON. NO PROSE. NO MARKDOWN FENCES. NO EXPLANATION.

You must output exactly one JSON object matching:
{
  "failure": "string (5-200 chars)",
  "root_cause": "string (10-500 chars)",
  "evidence": [
    {"claim": "string (5-300 chars)", "source": "factsheet|trace|coa|source_file", "value": "string (1-200 chars)"}
  ],
  "suggested_fix": "string (10-500 chars)",
  "confidence": 0.0 to 1.0,
  "cannot_determine": true or false
}

CRITICAL:
- Every evidence item MUST have all 3 fields: claim, source, value.
- If cannot determine, set cannot_determine=true AND confidence<=0.5.
- Do NOT wrap in markdown fences.
- Do NOT write any text outside the JSON object.
"""


class Diagnostician:
    def __init__(
        self,
        llm=None,  # LLMClient | SafeLLMClient | None
        retry_policy: RetryPolicy | None = None,
        safe_mode: bool = False,
    ):
        """
        safe_mode=True: wraps LLMClient in SafeLLMClient with redaction + audit.
        Requires .env for OPENROUTER_API_KEY (same as before).
        """
        if llm is None:
            from src.fde.ai.llm_client import LLMClient
            base = LLMClient()
        else:
            base = llm

        if safe_mode and not hasattr(base, "redact_entities"):
            # Wrap raw client
            from src.fde.ai.security.redaction import Redactor
            from src.fde.ai.security.audit_log import AuditLog
            from src.fde.ai.security.safe_llm_client import SafeLLMClient
            from pathlib import Path as _Path
            base = SafeLLMClient(
                inner=base,
                redactor=Redactor(),
                audit_log=AuditLog(_Path("outputs/_audit/llm_calls.jsonl")),
            )

        self.llm = base
        self.retry_policy = retry_policy or RetryPolicy()

    def diagnose(self, verdict: GuardianVerdict,
                 trace_path: Path | None = None) -> DiagnosisResult:
        # === B: facts=None → explicit failure (no crash) ===
        if verdict.facts is None:
            return DiagnosisResult(
                failure=DiagnosisFailure(
                    reason="empty_input",
                    validation_error="Guardian returned facts=None (empty or unbuildable ledger)",
                    stage="pre_diagnose",
                ),
                human_review_required=True,
            )

        # Find failed check
        failed_check = next(
            (c for c in verdict.checks if c.status == CheckStatus.FAIL), None,
        )
        if not failed_check:
            return DiagnosisResult(
                failure=DiagnosisFailure(
                    reason="no_failed_check",
                    validation_error="Guardian verdict has no FAIL checks",
                    stage="pre_diagnose",
                ),
                human_review_required=False,
            )

        context = self._build_context(verdict, failed_check, trace_path)
        attempts: list[DiagnosisAttempt] = []
        total_cost = 0.0

        for attempt_num in range(1, self.retry_policy.max_attempts + 1):
            system = SYSTEM_PROMPT if attempt_num == 1 else STRICT_SYSTEM_PROMPT

            try:
                # Redact PII when safe client is in use
                chat_kwargs = {
                    "system": system,
                    "user": context,
                    "max_tokens": 800,
                }
                from src.fde.ai.security.safe_llm_client import SafeLLMClient
                if isinstance(self.llm, SafeLLMClient):
                    chat_kwargs["redact_entities"] = [verdict.facts.entity]
                    chat_kwargs["redact_run_ids"] = [verdict.facts.run_id]
                llm_result = self.llm.chat(**chat_kwargs)
            except Exception as e:
                return DiagnosisResult(
                    failure=DiagnosisFailure(
                        reason="llm_call_failed",
                        validation_error=str(e)[:200],
                        stage=f"llm_call_attempt_{attempt_num}",
                        retry_attempted=(attempt_num > 1),
                    ),
                    attempts=attempts,
                    total_cost_usd=total_cost,
                    human_review_required=True,
                )

            cost = llm_result["cost_usd"]
            total_cost += cost

            # Budget cap
            if total_cost > self.retry_policy.budget_per_diagnosis_usd:
                attempts.append(DiagnosisAttempt(
                    attempt_num=attempt_num,
                    llm_output=llm_result["content"][:500],
                    cost_usd=cost, success=False,
                ))
                return DiagnosisResult(
                    failure=DiagnosisFailure(
                        reason="budget_exceeded",
                        validation_error=(
                            f"Budget ${self.retry_policy.budget_per_diagnosis_usd} "
                            f"exceeded (spent ${total_cost:.6f})"
                        ),
                        stage=f"attempt_{attempt_num}",
                        retry_attempted=(attempt_num > 1),
                    ),
                    attempts=attempts,
                    total_cost_usd=total_cost,
                    human_review_required=True,
                )

            content = self._strip_fences(llm_result["content"])

            # Try parse
            try:
                data = json.loads(content)
            except json.JSONDecodeError as e:
                attempts.append(DiagnosisAttempt(
                    attempt_num=attempt_num,
                    llm_output=content[:500],
                    pydantic_error=f"JSON parse: {str(e)[:150]}",
                    cost_usd=cost, success=False,
                ))
                continue

            # Try schema
            try:
                diagnosis = Diagnosis(**data)
            except Exception as e:
                attempts.append(DiagnosisAttempt(
                    attempt_num=attempt_num,
                    llm_output=content[:500],
                    pydantic_error=f"Schema: {str(e)[:150]}",
                    cost_usd=cost, success=False,
                ))
                continue

            # Success
            attempts.append(DiagnosisAttempt(
                attempt_num=attempt_num,
                llm_output=content[:500],
                cost_usd=cost, success=True,
            ))

            verification = self._verify_evidence(diagnosis, verdict)

            return DiagnosisResult(
                diagnosis=diagnosis,
                attempts=attempts,
                total_cost_usd=total_cost,
                verification_passed=verification["passed"],
                verification_notes=verification["notes"],
                human_review_required=not verification["passed"],
            )

        # All attempts failed
        last_attempt = attempts[-1] if attempts else None
        return DiagnosisResult(
            failure=DiagnosisFailure(
                reason="all_retries_failed",
                raw_llm_output=last_attempt.llm_output if last_attempt else "",
                validation_error=(
                    last_attempt.pydantic_error if last_attempt and last_attempt.pydantic_error
                    else "Unknown failure"
                ),
                stage="llm_schema_validation",
                retry_attempted=len(attempts) > 1,
                retry_succeeded=False,
            ),
            attempts=attempts,
            total_cost_usd=total_cost,
            human_review_required=True,
        )

    def _build_context(self, verdict, failed_check, trace_path):
        facts = verdict.facts  # guaranteed non-None (checked above)

        parts = [
            f"FAILURE: {failed_check.name}",
            f"DETAIL: {failed_check.detail}",
            f"EVIDENCE FROM CHECK: {json.dumps(failed_check.evidence, default=str)}",
            "",
            f"FACTSHEET (real numbers from engine):",
            f"  run_id: {facts.run_id}",
            f"  entity: {facts.entity}",
            f"  period: {facts.period}",
            f"  row_count: {facts.row_count}",
            f"  quarantine_count: {facts.quarantine_count}",
            f"  account codes with values (first 20):",
        ]
        for code, amt in list(facts.numbers.items())[:20]:
            parts.append(f"    {code}: {amt}")

        if trace_path and Path(trace_path).exists():
            parts.append("")
            parts.append(f"TRACE (last 5 events):")
            try:
                lines = Path(trace_path).read_text().splitlines()[-5:]
                for line in lines:
                    parts.append(f"  {line[:200]}")
            except Exception:
                pass

        return "\n".join(parts)

    def _strip_fences(self, content: str) -> str:
        content = content.strip()
        content = re.sub(r"^```json\s*", "", content)
        content = re.sub(r"^```\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
        return content.strip()

    def _verify_evidence(self, diagnosis, verdict):
        notes = []
        passed = True
        facts = verdict.facts

        for ev in diagnosis.evidence:
            if ev.source == "factsheet":
                found = False
                for code, amt in facts.numbers.items():
                    amt_str = str(amt)
                    if code in ev.claim or code in ev.value or amt_str in ev.value:
                        found = True
                        break
                if not found:
                    notes.append(f"UNVERIFIED: {ev.claim[:80]}")
                    passed = False
                else:
                    notes.append(f"VERIFIED: {ev.claim[:80]}")
            else:
                notes.append(f"CLAIM ({ev.source}): {ev.claim[:80]} (manual review)")

        return {"passed": passed, "notes": notes}
