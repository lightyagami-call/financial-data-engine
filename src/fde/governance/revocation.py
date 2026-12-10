"""G8: Safe revocation — simulate impact before removing waiver."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from src.fde.governance.registry import RegisteredWaiver, WaiverRegistry


@dataclass
class RevocationImpact:
    waiver_id: str
    would_break_checks: list[str]
    risk_level: str  # "safe" | "risky" | "blocked"
    recommendation: str


class RevocationError(Exception):
    pass


class RevocationService:
    """Simulate removal first, block if unsafe."""

    def __init__(self, registry: WaiverRegistry):
        self.registry = registry

    def simulate_revoke(
        self, waiver_id: str,
        check_simulator: Optional[Callable[[RegisteredWaiver], list[str]]] = None,
    ) -> RevocationImpact:
        """Simulate revoking without actually removing."""
        waiver = next(
            (w for w in self.registry.waivers if w.waiver_id == waiver_id),
            None,
        )
        if waiver is None:
            raise RevocationError(f"Waiver not found: {waiver_id}")

        # Default simulator: check if any active dependent checks would break
        if check_simulator:
            broken = check_simulator(waiver)
        else:
            # Assume revocation safe if waiver expired (no active use)
            if waiver.expires_at and waiver.expires_at < datetime.now(timezone.utc).date():
                broken = []
            else:
                # Conservative: mark as potentially breaking
                broken = [waiver.check_name]

        if not broken:
            risk = "safe"
            rec = f"Safe to revoke — no active dependent checks"
        elif len(broken) <= 1:
            risk = "risky"
            rec = f"Risky — would break: {broken}. Fix root cause first."
        else:
            risk = "blocked"
            rec = f"BLOCKED — would break {len(broken)} checks. Cannot revoke."

        return RevocationImpact(
            waiver_id=waiver_id,
            would_break_checks=broken,
            risk_level=risk,
            recommendation=rec,
        )

    def revoke(
        self, waiver_id: str, actor: str, reason: str,
        force: bool = False,
    ) -> RegisteredWaiver:
        """Revoke — must simulate first. Force only for safe cases."""
        impact = self.simulate_revoke(waiver_id)
        if impact.risk_level == "blocked" and not force:
            raise RevocationError(
                f"Cannot revoke {waiver_id}: {impact.recommendation}"
            )
        if impact.risk_level == "risky" and not force:
            raise RevocationError(
                f"Risky revocation: {impact.recommendation}. "
                f"Fix root cause first, or use force=True with documented reason."
            )

        waiver = next(
            (w for w in self.registry.waivers if w.waiver_id == waiver_id),
            None,
        )
        if waiver is None:
            raise RevocationError(f"Waiver not found: {waiver_id}")

        self.registry.waivers.remove(waiver)
        return waiver
