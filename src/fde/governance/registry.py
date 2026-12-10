"""G5 (conflicts) + G7 (expiry) + G9 (metrics) — waiver registry."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Optional
import json


@dataclass
class RegisteredWaiver:
    waiver_id: str
    check_name: str
    entity: str
    fiscal_years: list[int]
    approved_at: date
    expires_at: Optional[date] = None
    accounting_standard: Optional[str] = None
    requested_by: str = ""
    approved_by: str = ""
    amount_pct: float = 0.0
    last_reviewed_at: Optional[date] = None


REVIEW_CADENCE_DAYS = {
    "cross_statement_cash": 90,
    "cf_math": 180,
}


@dataclass
class Conflict:
    waiver_a: str
    waiver_b: str
    overlapping_years: list[int]
    check_name: str
    entity: str


@dataclass
class WaiverRegistry:
    waivers: list[RegisteredWaiver] = field(default_factory=list)

    # --- G5: Conflicts ---
    def detect_conflicts(self) -> list[Conflict]:
        conflicts: list[Conflict] = []
        for i, a in enumerate(self.waivers):
            for b in self.waivers[i + 1:]:
                if (a.check_name == b.check_name
                    and a.entity == b.entity):
                    overlap = set(a.fiscal_years) & set(b.fiscal_years)
                    if overlap:
                        conflicts.append(Conflict(
                            waiver_a=a.waiver_id,
                            waiver_b=b.waiver_id,
                            overlapping_years=sorted(overlap),
                            check_name=a.check_name,
                            entity=a.entity,
                        ))
        return conflicts

    def load_and_validate(self) -> tuple[bool, str]:
        """Load-time validation. Returns (is_valid, error)."""
        conflicts = self.detect_conflicts()
        if conflicts:
            msgs = [
                f"{c.waiver_a} vs {c.waiver_b} on {c.check_name} "
                f"({c.entity}): years {c.overlapping_years}"
                for c in conflicts
            ]
            return False, "Conflicts: " + "; ".join(msgs)
        return True, ""

    # --- G7: Expiry / Review ---
    def get_overdue_reviews(self, today: Optional[date] = None) -> list[RegisteredWaiver]:
        today = today or date.today()
        overdue = []
        for w in self.waivers:
            cadence = REVIEW_CADENCE_DAYS.get(w.check_name, 180)
            last = w.last_reviewed_at or w.approved_at
            days_since = (today - last).days
            if days_since > cadence:
                overdue.append(w)
        return overdue

    def get_expired(self, today: Optional[date] = None) -> list[RegisteredWaiver]:
        today = today or date.today()
        return [
            w for w in self.waivers
            if w.expires_at is not None and w.expires_at < today
        ]

    def get_near_expiry(
        self, within_days: int = 30, today: Optional[date] = None,
    ) -> list[RegisteredWaiver]:
        today = today or date.today()
        cutoff = today + timedelta(days=within_days)
        return [
            w for w in self.waivers
            if w.expires_at is not None
            and today <= w.expires_at <= cutoff
        ]

    # --- G9: Metrics ---
    def metrics(self, today: Optional[date] = None) -> dict:
        today = today or date.today()
        by_check: dict[str, int] = {}
        by_entity: dict[str, int] = {}
        for w in self.waivers:
            by_check[w.check_name] = by_check.get(w.check_name, 0) + 1
            by_entity[w.entity] = by_entity.get(w.entity, 0) + 1

        expired = self.get_expired(today)
        overdue = self.get_overdue_reviews(today)
        near = self.get_near_expiry(today=today)

        oldest = min((w.approved_at for w in self.waivers), default=None)
        newest = max((w.approved_at for w in self.waivers), default=None)

        return {
            "total_active": len(self.waivers),
            "by_check": by_check,
            "by_entity": by_entity,
            "expired_count": len(expired),
            "overdue_review_count": len(overdue),
            "near_expiry_30d_count": len(near),
            "conflict_count": len(self.detect_conflicts()),
            "oldest_approval": oldest.isoformat() if oldest else None,
            "newest_approval": newest.isoformat() if newest else None,
        }


def load_registry_from_json(path: Path) -> WaiverRegistry:
    """Load waivers from JSON file (compatible with cf_waivers.json format)."""
    path = Path(path)
    if not path.exists():
        return WaiverRegistry()

    data = json.loads(path.read_text())
    waivers: list[RegisteredWaiver] = []
    for item in data:
        waiver_id = item.get("id") or f"w_{len(waivers) + 1}"
        # cf_waivers.json format: {file, identifier, reason, reviewed_by, reviewed_at}
        # Map to RegisteredWaiver
        fiscal_years = item.get("fiscal_years")
        if not fiscal_years:
            # Try to parse from "year" field or "identifier"
            yr = item.get("year")
            fiscal_years = [int(yr)] if yr else []

        check_name = item.get("check_name") or "cross_statement_cash"
        entity = item.get("entity") or "UNKNOWN"
        reviewed = item.get("reviewed_at")
        approved_at = date.fromisoformat(reviewed) if reviewed else date.today()

        waivers.append(RegisteredWaiver(
            waiver_id=waiver_id,
            check_name=check_name,
            entity=entity,
            fiscal_years=fiscal_years,
            approved_at=approved_at,
            approved_by=item.get("reviewed_by", ""),
            accounting_standard=item.get("accounting_standard"),
            amount_pct=item.get("amount_pct", 0.0),
            last_reviewed_at=approved_at,
        ))
    return WaiverRegistry(waivers=waivers)
