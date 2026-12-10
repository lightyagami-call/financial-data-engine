"""SafeLLMClient — wraps LLMClient with redaction + audit log.
Single choke point: all agents use this instead of raw LLMClient."""
import hashlib
from typing import Optional

from src.fde.ai.llm_client import LLMClient
from src.fde.ai.security.redaction import Redactor
from src.fde.ai.security.audit_log import AuditLog


class SafeLLMClient:
    """
    Drop-in for LLMClient. Same .chat() signature + 2 optional params:
    - redact_entities: list[str] — replaced with [ENTITY_NN]
    - redact_run_ids: list[str] — replaced with [RUN_NN]

    Every call logged to audit_log (hash-only, no PII).
    """

    def __init__(self, inner: LLMClient, redactor: Redactor, audit_log: AuditLog):
        self.inner = inner
        self.redactor = redactor
        self.audit_log = audit_log

    def chat(
        self,
        system: str,
        user: str,
        max_tokens: int = 500,
        redact_entities: Optional[list[str]] = None,
        redact_run_ids: Optional[list[str]] = None,
    ) -> dict:
        # 1. Redact
        redacted_user, rmap = self.redactor.redact(
            user,
            entities=redact_entities,
            run_ids=redact_run_ids,
        )

        # 2. Hash prompt (no PII)
        prompt_hash = hashlib.sha256(
            (system + "|" + redacted_user).encode()
        ).hexdigest()[:16]

        # 3. Call inner
        result = self.inner.chat(system=system, user=redacted_user, max_tokens=max_tokens)

        # 4. Hash the REDACTED response (no PII in hash source)
        response_hash = hashlib.sha256(result["content"].encode()).hexdigest()[:16]

        # 5. DE-REDACT response so caller sees original values (transparency)
        de_redacted_content = rmap.de_redact(result["content"])

        # 5. Audit log — defensive .get() so arbitrary inner clients work
        self.audit_log.write({
            "event": "llm_call",
            "prompt_hash": prompt_hash,
            "response_hash": response_hash,
            "tokens_in": result.get("tokens_in", 0),
            "tokens_out": result.get("tokens_out", 0),
            "cost_usd": result.get("cost_usd", 0.0),
            "entities_redacted": len(redact_entities or []),
            "run_ids_redacted": len(redact_run_ids or []),
            "total_redactions": rmap.entity_counter + rmap.run_counter,
        })

        # 6. Return de-redacted response (external LLM saw tokens, internal sees real)
        return {**result, "content": de_redacted_content}
