"""
Report banner — doc §2 risk #11.
Provenance hamesha dikhna chahiye. Synthetic kabhi real na lage.
"""

from src.fde.contract import Provenance


def banner(provenance: Provenance) -> str:
    if provenance == "synthetic":
        return "*** SYNTHETIC DATA — not real-file validated ***"
    return "*** REAL ANONYMIZED — golden sample required ***"
