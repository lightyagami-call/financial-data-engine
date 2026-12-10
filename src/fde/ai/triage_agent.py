"""Triage Agent — quarantine → 4-type classification. Deterministic first."""
import json
import re
from pathlib import Path

import polars as pl

from src.fde.ai.llm_client import LLMClient
from src.fde.ai.triage_models import (
    TriageReport, TriageEntry, TriageEvidence, IssueType,
)
from src.fde.config import CoaConfig


SYSTEM_PROMPT = """You are a quarantine diagnostician for a financial data engine.

A row failed to map to an account code. Classify the issue into ONE type.

ISSUE TYPES (choose exactly one):
1. mapping_miss — label exists but no COA account matches. Fix: add alias or new account.
2. data_quality — source data has error (#REF!, blank, wrong sign). Fix: source correction or waiver.
3. standard_change — accounting standard changed (ASU, IFRS update). Fix: waiver with documented standard.
4. engine_bug — our code failed to parse correctly. Fix: code patch + regression test.
5. unknown — cannot determine from available data.

RULES:
- Output ONLY valid JSON array matching TriageEntry schema.
- Every entry MUST have evidence citing actual values.
- If you don't know, use issue_type="unknown" with confidence<=0.5.
- Do not invent labels or COA codes.
- suggested_action must be concrete and actionable.

JSON array:
[
  {
    "row_id": int,
    "source_label": "exact label from input",
    "issue_type": "mapping_miss"|"data_quality"|"standard_change"|"engine_bug"|"unknown",
    "root_cause": "short explanation",
    "evidence": [{"claim": "str", "source": "quarantine"|"factsheet"|"coa"|"trace"|"fuzzy", "value": "str"}],
    "suggested_action": "concrete fix",
    "confidence": 0.0-1.0,
    "cannot_determine": true|false,
    "requires_human_review": true
  }
]
"""


ERROR_PATTERN = re.compile(r"#REF|#N/A|#DIV/0|#VALUE|#NAME", re.IGNORECASE)


class TriageAgent:
    """Classify quarantined rows. Deterministic signals first, LLM for ambiguous."""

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

    def triage(
        self,
        run_id: str,
        quarantine_path: Path,
        coa: CoaConfig,
        trace_path: Path | None = None,
    ) -> TriageReport:
        qdf = pl.read_parquet(quarantine_path)
        if qdf.height == 0:
            return TriageReport(run_id=run_id, total_quarantined=0, entries=[])

        trace_context = self._load_trace(trace_path) if trace_path else {}

        entries: list[TriageEntry] = []
        ambiguous: list[dict] = []

        for i, row in enumerate(qdf.iter_rows(named=True), start=1):
            entry = self._classify_deterministic(row, i, trace_context, coa)
            if entry is not None:
                entries.append(entry)
            else:
                ambiguous.append({"row_id": i, "row": row})

        # LLM for ambiguous
        if ambiguous:
            entries.extend(self._llm_classify(ambiguous, coa, trace_context))

        # Sort by row_id for deterministic output
        entries.sort(key=lambda e: e.row_id)

        return TriageReport(
            run_id=run_id,
            total_quarantined=qdf.height,
            entries=entries,
        )

    # --- Deterministic classification ---

    def _classify_deterministic(
        self, row: dict, row_id: int, trace_context: dict, coa: CoaConfig,
    ) -> TriageEntry | None:
        label = str(row.get("source_label", "")).strip()
        method = str(row.get("method", ""))
        reason = str(row.get("reason", ""))
        top_candidate = row.get("top_candidate")
        top_score = row.get("top_score") or 0.0

        # Signal 0: empty label (cleaned from #REF!/blank) → data_quality
        if not label:
            source_row = row.get("source_row")
            return TriageEntry(
                row_id=row_id,
                source_label="[EMPTY_AFTER_CLEANING]",
                issue_type="data_quality",
                root_cause=(
                    f"Label became empty after pipeline cleaning "
                    f"(likely #REF!, blank cell, or unrecognized error marker). "
                    f"source_row={source_row}"
                ),
                evidence=[
                    TriageEvidence(
                        claim="source_label is empty string in quarantine",
                        source="quarantine",
                        value=f"method={method}, reason={reason}",
                    ),
                    TriageEvidence(
                        claim="Original value lost during cleaning step",
                        source="trace",
                        value="check cell_fixes.parquet for source_row's before-value",
                    ),
                ],
                suggested_action=(
                    "Inspect cell_fixes.parquet (source_row) to recover original label. "
                    "If #REF! → correct source file. If unrecoverable → document as waiver."
                ),
                confidence=0.95,
                requires_human_review=True,
            )

        # Signal 1: error characters → data_quality
        if ERROR_PATTERN.search(label):
            return TriageEntry(
                row_id=row_id, source_label=label,
                issue_type="data_quality",
                root_cause=f"Source cell contains Excel error marker: {label[:50]}",
                evidence=[
                    TriageEvidence(claim="Label matches error pattern", source="quarantine", value=label[:100]),
                    TriageEvidence(claim="Known error markers: #REF!, #N/A, #DIV/0!", source="quarantine", value="regex match"),
                ],
                suggested_action="Correct source file: replace error cell with actual value, or mark as waiver if unrecoverable",
                confidence=0.95,
                requires_human_review=True,
            )

        # Signal 2: trace shows exception → engine_bug
        if trace_context.get("exception") and not top_candidate:
            return TriageEntry(
                row_id=row_id, source_label=label,
                issue_type="engine_bug",
                root_cause=f"Pipeline raised exception for this row: {trace_context.get('exception_type', 'unknown')}",
                evidence=[
                    TriageEvidence(claim="Exception captured in trace", source="trace", value=str(trace_context.get("exception"))[:200]),
                    TriageEvidence(claim="No fuzzy candidate found", source="fuzzy", value="none"),
                ],
                suggested_action="Check trace.jsonl for stack trace; add regression test for this pattern",
                confidence=0.75,
                requires_human_review=True,
            )

        # Signal 3: fuzzy candidate strong → mapping_miss
        if top_candidate and top_score and float(top_score) >= 0.70:
            return TriageEntry(
                row_id=row_id, source_label=label,
                issue_type="mapping_miss",
                root_cause=f"Fuzzy candidate '{top_candidate}' at {float(top_score):.0%} but below auto-apply threshold",
                evidence=[
                    TriageEvidence(claim="Fuzzy match found", source="fuzzy", value=f"{top_candidate} ({float(top_score):.2f})"),
                    TriageEvidence(claim="Quarantine reason", source="quarantine", value=reason),
                ],
                suggested_action=f"Add '{label}' as alias to account '{top_candidate}' or approve via fuzzy approval workflow",
                confidence=0.85,
                requires_human_review=True,
            )

        # Signal 4: method=unresolved + low score → likely mapping_miss (new account needed)
        if method == "unresolved" and (not top_score or float(top_score) < 0.50):
            return TriageEntry(
                row_id=row_id, source_label=label,
                issue_type="mapping_miss",
                root_cause=f"No COA match found. Best fuzzy score: {float(top_score) if top_score else 0:.2f}",
                evidence=[
                    TriageEvidence(claim="No confident fuzzy match", source="fuzzy", value=f"top={top_candidate or 'none'}, score={float(top_score) if top_score else 0:.2f}"),
                    TriageEvidence(claim="COA account count", source="coa", value=str(len(coa.accounts))),
                ],
                suggested_action="Run COA Drafter to propose new account mapping, or add label to existing account alias",
                confidence=0.80,
                requires_human_review=True,
            )

        return None  # ambiguous → LLM

    # --- LLM classification for ambiguous ---

    def _llm_classify(
        self, ambiguous: list[dict], coa: CoaConfig, trace_context: dict,
    ) -> list[TriageEntry]:
        coa_summary = "\n".join(f"{a.code}: {a.name}" for a in coa.accounts[:30])

        rows_text = []
        for item in ambiguous:
            r = item["row"]
            rows_text.append(
                f"- row_id={item['row_id']}, label='{r.get('source_label')}', "
                f"method={r.get('method')}, reason={r.get('reason')}, "
                f"top_candidate={r.get('top_candidate')}, top_score={r.get('top_score')}"
            )

        user_prompt = (
            f"REFERENCE COA (partial):\n{coa_summary}\n\n"
            f"AMBIGUOUS QUARANTINE ROWS:\n" + "\n".join(rows_text)
        )

        try:
            result = self.llm.chat(
                system=SYSTEM_PROMPT, user=user_prompt, max_tokens=1500,
            )
        except Exception as e:
            return [self._unknown(item["row_id"], item["row"], f"LLM failed: {str(e)[:80]}") for item in ambiguous]

        content = result["content"].strip()
        content = re.sub(r"^```json\s*", "", content)
        content = re.sub(r"^```\s*", "", content)
        content = re.sub(r"\s*```$", "", content)

        try:
            data = json.loads(content)
            if not isinstance(data, list):
                raise ValueError("not a list")
        except Exception:
            return [self._unknown(item["row_id"], item["row"], "LLM JSON parse failed") for item in ambiguous]

        entries: list[TriageEntry] = []
        expected_ids = {item["row_id"] for item in ambiguous}

        for item in data:
            try:
                entry = TriageEntry(**item)
                if entry.row_id in expected_ids:
                    entries.append(entry)
            except Exception:
                continue

        # Fill missing
        returned_ids = {e.row_id for e in entries}
        for item in ambiguous:
            if item["row_id"] not in returned_ids:
                entries.append(self._unknown(
                    item["row_id"], item["row"], "LLM skipped this row"
                ))

        return entries

    def _unknown(self, row_id: int, row: dict, reason: str) -> TriageEntry:
        label = str(row.get("source_label", "")).strip()
        if not label:
            label = "[EMPTY_AFTER_CLEANING]"
        return TriageEntry(
            row_id=row_id, source_label=label,
            issue_type="unknown",
            root_cause=reason[:300],
            evidence=[TriageEvidence(
                claim="Auto-classification could not determine",
                source="quarantine",
                value=reason[:200],
            )],
            suggested_action="Manual review required — no automated classification succeeded",
            confidence=0.0,
            cannot_determine=True,
            requires_human_review=True,
        )

    def _load_trace(self, trace_path: Path) -> dict:
        if not trace_path or not trace_path.exists():
            return {}
        try:
            import json as _json
            for line in trace_path.read_text().splitlines():
                evt = _json.loads(line)
                if evt.get("event") == "stage_fail":
                    return {
                        "exception": evt.get("exception", {}).get("msg", ""),
                        "exception_type": evt.get("exception", {}).get("type", ""),
                        "stage": evt.get("stage"),
                    }
        except Exception:
            pass
        return {}
