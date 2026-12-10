"""Journal integrity checks. The unit of quarantine for journals is the ENTRY, not the line:
quarantining one leg of a balanced entry would silently unbalance the books."""
from __future__ import annotations

import hashlib
from collections import defaultdict


def group_entries(lines: list[dict]) -> dict[str, list[dict]]:
    g: dict[str, list[dict]] = defaultdict(list)
    for ln in lines:
        g[ln["entry_id"]].append(ln)
    return g


def verify_entry_balance(lines: list[dict]) -> list[dict]:
    """[R-TB-03] every entry: sum(debits) == sum(credits). Returns the imbalanced entries."""
    bad = []
    for eid, ls in group_entries(lines).items():
        dr = sum(l["debit_minor"] for l in ls)
        cr = sum(l["credit_minor"] for l in ls)
        if dr != cr:
            bad.append({"entry_id": eid, "debit_minor": dr, "credit_minor": cr, "diff_minor": dr - cr,
                        "rows": [l["source_row"] for l in ls]})
    return bad


def multi_date_entries(lines: list[dict]) -> list[str]:
    return [eid for eid, ls in group_entries(lines).items() if len({l["posting_date"] for l in ls}) > 1]


def fingerprint(entry_lines: list[dict]) -> str:
    # description is part of the identity: two customers paying $99 on the same day are NOT duplicates,
    # but the same memo + date + accounts + amounts under a new entry id is a double import.
    key = "|".join(sorted(f'{l["posting_date"]}:{l["account_code"]}:{l["debit_minor"]}:{l["credit_minor"]}:{l.get("description","")}'
                          for l in entry_lines))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def duplicate_entries(lines: list[dict]) -> list[list[str]]:
    """Entries with identical content under different ids — likely a double import. WARN, not quarantine
    (recurring entries such as monthly rent are legitimately identical across months, so date is in the key)."""
    seen: dict[str, list[str]] = defaultdict(list)
    for eid, ls in group_entries(lines).items():
        seen[fingerprint(ls)].append(eid)
    return [ids for ids in seen.values() if len(ids) > 1]
