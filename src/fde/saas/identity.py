"""Customer identity resolution — the hard problem of Phase 4.

Principle: NEVER auto-merge on fuzzy similarity alone. A false merge silently corrupts every downstream
KPI (two customers' MRR become one); a missed merge only shows up as extra churn+new that a human can
review. So:
  * exact match on the canonical form (case/punctuation/legal-suffix folded)  -> same customer (auto)
  * fuzzy-near but different canonical form                                   -> kept SEPARATE + queued for review
  * a reviewer-approved merge ('approved_merges')                             -> merged, with evidence
customer_key is a stable hash of the canonical form, so the same customer gets the same key across runs.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

LEGAL = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "gmbh",
         "plc", "sa", "ag", "bv", "pty", "lp", "llp", "pvt", "srl", "oy", "ab"}


def canonical(name: str) -> str:
    """Case/accent/punctuation/legal-suffix folded form. UNICODE-AWARE: the previous ascii-only version silently
    erased Cyrillic / CJK / Arabic names to '' (found by property-based testing), turning real customers into
    'unresolved'. Accents are stripped; letters of every script are kept."""
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(ch for ch in s if not unicodedata.category(ch).startswith("M"))
    s = s.casefold().replace("\u0131", "i").replace("&", " and ")   # Turkish dotless i: KIRMIZI == kırmızı
    s = re.sub(r"[^\w\s]|_", " ", s)
    toks = [t for t in s.split() if t]
    while toks and toks[-1] in LEGAL:
        toks.pop()
    return " ".join(toks)


def key_for(canon: str) -> str:
    return "C-" + hashlib.sha1(canon.encode()).hexdigest()[:10].upper()


@dataclass
class IdentityResult:
    mapping: dict = field(default_factory=dict)           # source name -> customer_key
    rows: list = field(default_factory=list)              # evidence rows
    review_queue: list = field(default_factory=list)      # near-duplicates that were NOT merged
    unresolved: list = field(default_factory=list)        # empty / unusable names


def resolve_names(names: list[str], approved_merges: list[tuple[str, str]] | None = None,
                  approved_distinct: list[tuple[str, str]] | None = None,
                  review_threshold: float = 85.0) -> IdentityResult:
    res = IdentityResult()
    uniq = sorted({n for n in names if n is not None and str(n).strip()})
    res.unresolved = [n for n in names if n is None or not str(n).strip() or not canonical(n)]
    canon_of = {n: canonical(n) for n in uniq}
    canon_of = {n: c for n, c in canon_of.items() if c}
    # union-find over canonical forms for approved merges
    parent = {c: c for c in set(canon_of.values())}
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    merged_pairs = set()
    for a, b in (approved_merges or []):
        ca, cb = canonical(a), canonical(b)
        if ca in parent and cb in parent and find(ca) != find(cb):
            parent[find(cb)] = find(ca); merged_pairs.add(frozenset((ca, cb)))
    distinct = {frozenset((canonical(a), canonical(b))) for a, b in (approved_distinct or [])}
    for n, c in canon_of.items():
        root = find(c)
        res.mapping[n] = key_for(root)
        res.rows.append({"source_name": n, "canonical": c, "customer_key": key_for(root),
                         "method": "approved_merge" if root != c else "exact_canonical"})
    canons = sorted(set(parent))
    for i, a in enumerate(canons):
        for b in canons[i + 1:]:
            if find(a) == find(b) or frozenset((a, b)) in distinct:
                continue
            score = max(fuzz.ratio(a, b), fuzz.token_sort_ratio(a, b))
            if score >= review_threshold:
                res.review_queue.append({"a": a, "b": b, "score": round(score, 1),
                                         "key_a": key_for(a), "key_b": key_for(b),
                                         "action": "approve_merge or approve_distinct"})
    return res
