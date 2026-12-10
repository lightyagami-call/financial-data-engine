"""
Promote — fuzzy match ko permanent alias banao (doc §4.5).
Next run se fuzzy bypass, 100% deterministic alias match.
"""

from datetime import date
from src.fde.pipeline.mapper.coa_mapper import COAMapper, COAEntry


def promote_fuzzy(
    mapper: COAMapper,
    source_label: str,
    account_code: str,
    approver: str,
    approved_at: date,
) -> COAEntry:
    """
    Fuzzy suggestion ko CoA mein permanent alias bana do.
    - account entry mein label alias ke roop mein add hota hai
    - alias index update hota hai (is session ke liye immediate effect)
    - next run: match() alias step pe hi resolve ho jayega, fuzzy nahi chalega
    """
    label = (source_label or "").strip()
    if not label:
        raise ValueError("source_label cannot be empty")
    if account_code not in mapper._code_index:
        raise ValueError(f"Unknown account_code: {account_code}")

    entry = mapper._code_index[account_code]
    existing = {a.lower() for a in entry.aliases}
    if label.lower() not in existing:
        entry.aliases.append(label)
    mapper._alias_index[label.lower()] = account_code
    return entry
