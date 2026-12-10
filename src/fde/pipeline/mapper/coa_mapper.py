"""COA mapper — code/alias/alias_prefix/rule/fuzzy. Normalization + aggressive prefix."""
from dataclasses import dataclass, field
from datetime import date
from typing import Optional
import re
import unicodedata
from rapidfuzz import fuzz, process
from src.fde.audit.mapping_evidence import MappingEvidence


def _normalize(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = s.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    s = s.replace("\u00a0", " ").replace("\u2007", " ").replace("\u202f", " ")
    s = s.replace("（", "(").replace("）", ")").replace("，", ",")
    s = s.replace("—", "-").replace("–", "-")
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


@dataclass
class COAEntry:
    account_code: str
    account_name: str
    aliases: list = field(default_factory=list)
    parent_code: Optional[str] = None
    statement: str = "income"
    account_class: str = "other"
    normal_balance: str = "credit"
    cash_flow_category: Optional[str] = None


@dataclass
class MatchResult:
    source_label: str
    account_code: Optional[str]
    method: str
    score: Optional[float]
    needs_approval: bool
    candidates: list = field(default_factory=list)

    def is_resolved(self):
        return self.account_code is not None and not self.needs_approval

    def to_evidence(self, approved_by=None, approved_at=None):
        if self.account_code is None:
            return None
        if self.method == "fuzzy" and not approved_by:
            return None
        method = "fuzzy+approval" if (self.method == "fuzzy" and approved_by) else self.method
        return MappingEvidence(
            source_label=self.source_label, account_code=self.account_code,
            method=method, score=self.score, approver=approved_by,
            approved_at=approved_at, reviewer_signoff=approved_by is not None,
        )


class COAMapper:
    def __init__(self, coa, rules=None, fuzzy_threshold=0.85, prefix_min_len=15):
        self.coa = coa
        self.rules = rules or []
        self.fuzzy_threshold = fuzzy_threshold
        self.prefix_min_len = prefix_min_len
        self._code_index = {e.account_code: e for e in coa}
        self._alias_index = {}
        self._code_by_name = {}
        for e in coa:
            self._alias_index[_normalize(e.account_name)] = e.account_code
            self._code_by_name[e.account_name] = e.account_code
            for a in e.aliases:
                self._alias_index[_normalize(a)] = e.account_code

    def match(self, label):
        if label is None:
            return MatchResult(str(label), None, "unresolved", None, False)
        s = str(label).strip()
        # Strip trailing .0 (Excel/Polars converts numeric codes to float)
        if s.endswith(".0") and len(s) > 2:
            s = s[:-2]
        if not s:
            return MatchResult(s, None, "unresolved", None, False)

        if s in self._code_index:
            return MatchResult(s, s, "code", 1.0, False)

        key = _normalize(s)
        if key in self._alias_index:
            return MatchResult(s, self._alias_index[key], "alias", 1.0, False)

        prefix_code = self._prefix_alias_match(s)
        if prefix_code:
            return MatchResult(s, prefix_code, "alias_prefix", 1.0, False)

        for pattern, code in self.rules:
            if re.match(pattern, s, re.IGNORECASE):
                return MatchResult(s, code, "rule", 1.0, False)

        candidates = self._fuzzy_candidates(s, top_n=3)
        if candidates:
            top_name, top_score = candidates[0]
            if top_score >= self.fuzzy_threshold:
                return MatchResult(s, self._code_by_name[top_name], "fuzzy", top_score,
                                   needs_approval=True, candidates=candidates)
            return MatchResult(s, None, "unresolved", top_score, False, candidates)
        return MatchResult(s, None, "unresolved", None, False)

    def match_many(self, labels):
        seen, out = {}, []
        for label in labels:
            if label not in seen:
                seen[label] = self.match(label)
            out.append(seen[label])
        return out

    def _prefix_alias_match(self, s, min_len=None):
        min_len = min_len or self.prefix_min_len
        s_clean = _normalize(s)
        candidates = []
        for alias_key, code in self._alias_index.items():
            a_clean = alias_key
            if len(s_clean) <= len(a_clean):
                shorter, longer = s_clean, a_clean
            else:
                shorter, longer = a_clean, s_clean
            if len(shorter) < min_len:
                continue
            if longer.startswith(shorter):
                candidates.append((len(shorter), code))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        return candidates[0][1]

    def _fuzzy_candidates(self, query, top_n=3):
        if not self._code_by_name:
            return []
        results = process.extract(query, list(self._code_by_name.keys()),
                                  scorer=fuzz.WRatio, limit=top_n)
        return [(name, score / 100.0) for name, score, _ in results]


def results_to_evidence(results, approvals=None, approval_date=None):
    approvals = approvals or {}
    out = []
    for r in results:
        approver = approvals.get(r.source_label)
        if r.needs_approval and not approver:
            continue
        ev = r.to_evidence(approved_by=approver, approved_at=approval_date)
        if ev is not None:
            out.append(ev)
    return out
