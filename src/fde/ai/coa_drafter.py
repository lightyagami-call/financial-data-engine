"""COA Drafter — labels → draft COA. Deterministic first, LLM fallback."""
import json
import re
from datetime import datetime, timezone

from src.fde.ai.coa_draft_models import (
    COADraft, COADraftEntry, COADraftEvidence,
)
from src.fde.ai.llm_client import LLMClient
from src.fde.config import CoaConfig
from src.fde.pipeline.mapper.coa_mapper import COAMapper, MatchResult


SYSTEM_PROMPT = """You are a financial COA drafter.

Given a list of source labels from a client's financial file, and a
reference COA (chart of accounts), suggest which COA account code each
label should map to.

STRICT RULES:
1. Output ONLY a valid JSON array. No prose, no markdown, no code fences.
2. suggested_code MUST be one of the codes in the provided COA. 
   If no reasonable match exists, set suggested_code=null.
3. Every entry must have evidence citing the COA account name you matched.
4. If you cannot confidently match, set cannot_determine=true and confidence<=0.5.
5. NEVER invent new codes. Only match to provided COA codes.
6. method must be "llm" for your suggestions.

JSON array of objects:
[
  {
    "source_label": "exact label text from input",
    "suggested_code": "code_from_provided_coa" | null,
    "suggested_name": "account name from COA" | null,
    "method": "llm",
    "confidence": 0.0-1.0,
    "evidence": [
      {"claim": "reasoning text", "source": "existing_coa", "value": "supporting info"}
    ],
    "cannot_determine": true | false
  }
]
"""


class COADrafter:
    """Draft COA for new labels against a reference COA template."""

    def __init__(self, llm=None, batch_size: int = 20, safe_mode: bool = False):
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
        self.batch_size = batch_size

    def draft(
        self,
        labels: list[str],
        existing_coa: CoaConfig,
        source_file: str,
    ) -> COADraft:
        """Main entry: labels + reference COA → COADraft (status='draft')."""
        labels = [str(l).strip() for l in labels if l and str(l).strip()]
        unique_labels = sorted(set(labels))

        if not unique_labels:
            return COADraft(
                source_file=source_file,
                version=self._version(),
                status="draft",
                existing_coa_version=existing_coa.version,
                entries=[],
            )

        mapper = COAMapper(existing_coa.to_entries())

        entries: list[COADraftEntry] = []
        unmatched: list[str] = []

        # Step 1: Deterministic match first (no LLM cost)
        for label in unique_labels:
            result = mapper.match(label)
            if result.method in ("code", "alias", "alias_prefix", "rule"):
                entries.append(self._from_deterministic(label, result, existing_coa))
            else:
                unmatched.append(label)

        # Step 2: LLM for unmatched, in batches
        for i in range(0, len(unmatched), self.batch_size):
            batch = unmatched[i : i + self.batch_size]
            entries.extend(self._llm_batch(batch, existing_coa))

        return COADraft(
            source_file=source_file,
            version=self._version(),
            status="draft",
            existing_coa_version=existing_coa.version,
            entries=entries,
        )

    # --- Internal helpers ---

    def _version(self) -> str:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        return f"0.1.0-draft-{ts}"

    def _from_deterministic(
        self, label: str, result: MatchResult, existing_coa: CoaConfig,
    ) -> COADraftEntry:
        name = None
        for acc in existing_coa.accounts:
            if acc.code == result.account_code:
                name = acc.name
                break

        method_map = {
            "code": "exact",
            "alias": "alias",
            "alias_prefix": "alias",
            "rule": "llm",  # rule isn't a direct match, still needs flag
        }
        method = method_map.get(result.method, "llm")
        confidence = 1.0 if method in ("exact", "alias") else 0.95

        return COADraftEntry(
            source_label=label,
            suggested_code=result.account_code,
            suggested_name=name,
            method=method,
            confidence=confidence,
            evidence=[COADraftEvidence(
                claim=f"Deterministic match via {result.method}",
                source="existing_coa",
                value=str(result.account_code),
            )],
        )

    def _semantic_verify(
        self, label: str, suggested_code: str, existing_coa: CoaConfig,
    ) -> tuple[bool, str]:
        """Independent check: does label semantically match COA account?
        Rejects hallucinated matches (e.g., 'HUD grants' -> 'Revenue')."""
        account_name = ""
        for acc in existing_coa.accounts:
            if acc.code == suggested_code:
                account_name = acc.name.lower()
                break

        if not account_name:
            return False, f"code {suggested_code} not found in COA"

        STOP = {"the", "and", "for", "from", "of", "in", "to", "a", "an", "&", "with"}

        def keywords(text: str) -> set[str]:
            words = set(re.findall(r"\b[a-z]{3,}\b", text.lower()))
            return words - STOP

        label_words = keywords(label)
        name_words = keywords(account_name)

        if not label_words:
            return False, "label has no meaningful keywords"

        overlap = label_words & name_words
        ratio = len(overlap) / len(label_words)

        if ratio < 0.30:
            return False, (
                f"low semantic overlap ({ratio:.0%}). "
                f"label={sorted(label_words)}, "
                f"account={sorted(name_words)}, "
                f"overlap={sorted(overlap)}"
            )

        return True, f"verified ({ratio:.0%} overlap: {sorted(overlap)})"

    def _llm_batch(
        self, labels: list[str], existing_coa: CoaConfig,
    ) -> list[COADraftEntry]:
        coa_summary = "\n".join(
            f"{a.code}: {a.name}" for a in existing_coa.accounts
        )
        user_prompt = (
            f"REFERENCE COA:\n{coa_summary}\n\n"
            f"LABELS TO MATCH:\n" + "\n".join(f"- {l}" for l in labels)
        )

        try:
            result = self.llm.chat(
                system=SYSTEM_PROMPT,
                user=user_prompt,
                max_tokens=2000,
            )
        except Exception as e:
            return [self._unresolved(l, f"LLM call failed: {str(e)[:80]}") for l in labels]

        content = result["content"].strip()
        content = re.sub(r"^```json\s*", "", content)
        content = re.sub(r"^```\s*", "", content)
        content = re.sub(r"\s*```$", "", content)

        try:
            data = json.loads(content)
            if not isinstance(data, list):
                raise ValueError("LLM did not return a list")
        except Exception:
            return [self._unresolved(l, "LLM JSON parse failed") for l in labels]

        coa_codes = {a.code for a in existing_coa.accounts}
        coa_name_by_code = {a.code: a.name for a in existing_coa.accounts}

        entries: list[COADraftEntry] = []
        label_lookup = {l: l for l in labels}

        for item in data:
            label = item.get("source_label", "").strip()
            code = item.get("suggested_code")

            if label not in label_lookup:
                # LLM hallucinated a label — skip
                continue

            # Anti-hallucination: verify code exists in COA
            if code and code not in coa_codes:
                entries.append(self._unresolved(
                    label, f"LLM invented code '{code}' not in reference COA"
                ))
                continue

            # Anti-hallucination: semantic verification
            if code:
                verified, reason = self._semantic_verify(label, code, existing_coa)
                if not verified:
                    entries.append(self._unresolved(
                        label, f"Semantic verify failed: {reason}"
                    ))
                    continue

            # Overwrite suggested_name with authoritative COA name
            if code and code in coa_name_by_code:
                item["suggested_name"] = coa_name_by_code[code]

            # Ensure method is llm
            item["method"] = "llm"

            try:
                entries.append(COADraftEntry(**item))
            except Exception as e:
                entries.append(self._unresolved(label, f"Schema reject: {str(e)[:80]}"))

        # Fill in any labels that LLM skipped entirely
        returned = {e.source_label for e in entries}
        for label in labels:
            if label not in returned:
                entries.append(self._unresolved(label, "LLM did not return this label"))

        return entries

    def _unresolved(self, label: str, reason: str) -> COADraftEntry:
        return COADraftEntry(
            source_label=label,
            suggested_code=None,
            suggested_name=None,
            method="unresolved",
            confidence=0.0,
            evidence=[COADraftEvidence(
                claim=reason[:200],
                source="reasoning",
                value="unresolved",
            )],
            cannot_determine=True,
        )
