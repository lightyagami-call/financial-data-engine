"""Redaction layer — PII replaced before LLM call. Per-run mapping stored privately."""
from dataclasses import dataclass, field
import re


@dataclass
class RedactionMap:
    entity_ids: dict[str, str] = field(default_factory=dict)
    run_ids: dict[str, str] = field(default_factory=dict)
    entity_counter: int = 0
    run_counter: int = 0

    def redact_entity(self, name: str) -> str:
        key = str(name).strip()
        if not key:
            return key
        if key not in self.entity_ids:
            self.entity_counter += 1
            self.entity_ids[key] = f"[ENTITY_{self.entity_counter:02d}]"
        return self.entity_ids[key]

    def redact_run_id(self, rid: str) -> str:
        key = str(rid).strip()
        if not key:
            return key
        if key not in self.run_ids:
            self.run_counter += 1
            self.run_ids[key] = f"[RUN_{self.run_counter:02d}]"
        return self.run_ids[key]

    def de_redact(self, text: str) -> str:
        """Reverse mapping — used on LLM output before verification."""
        out = text
        for original, token in self.entity_ids.items():
            out = out.replace(token, original)
        for original, token in self.run_ids.items():
            out = out.replace(token, original)
        return out


class Redactor:
    """
    Redacts specific identifiers from prompts. Amounts are NOT scaled by
    default (would break Diagnostician's math checks). Only identifiers
    replaced. Amounts treated as non-PII within this project scope —
    documented limitation, see docs/WEEK_5_SUMMARY.md.
    """

    def __init__(self):
        self.current_map = RedactionMap()

    def redact(
        self,
        prompt: str,
        entities: list[str] | None = None,
        run_ids: list[str] | None = None,
    ) -> tuple[str, RedactionMap]:
        out = prompt
        for e in (entities or []):
            if e and e.strip():
                out = out.replace(str(e), self.current_map.redact_entity(e))
        for r in (run_ids or []):
            if r and r.strip():
                out = out.replace(str(r), self.current_map.redact_run_id(r))
        return out, self.current_map
