"""G1: Policy layer — what's waivable and under what constraints."""
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import yaml


@dataclass(frozen=True)
class WaivableCheck:
    """One policy rule for a check type."""
    check_name: str
    allowed: bool
    requires_standard: bool = False
    max_years: int = 1
    max_amount_pct: float = 5.0
    never_waivable: bool = False


class WaiverPolicy:
    """Loaded from config/governance/waiver_policy.yaml."""

    def __init__(self, rules: dict[str, WaivableCheck], never_waivable: list[str]):
        self._rules = rules
        self._never = set(never_waivable)

    @classmethod
    def from_yaml(cls, path: Path) -> "WaiverPolicy":
        data = yaml.safe_load(Path(path).read_text())
        rules = {}
        for check_name, cfg in (data.get("waivable_checks") or {}).items():
            rules[check_name] = WaivableCheck(
                check_name=check_name,
                allowed=cfg.get("allowed", False),
                requires_standard=cfg.get("requires_standard", False),
                max_years=cfg.get("max_years", 1),
                max_amount_pct=cfg.get("max_amount_pct", 5.0),
            )
        return cls(rules=rules, never_waivable=data.get("never_waivable") or [])

    def get_rule(self, check_name: str) -> Optional[WaivableCheck]:
        return self._rules.get(check_name)

    def is_never_waivable(self, check_name: str) -> bool:
        return check_name in self._never

    def validate_proposal(
        self, check_name: str, years_affected: int,
        amount_pct: float, accounting_standard: Optional[str],
    ) -> tuple[bool, str]:
        """Returns (is_valid, reason_if_invalid)."""
        if self.is_never_waivable(check_name):
            return False, f"{check_name} is never waivable (policy)"
        rule = self.get_rule(check_name)
        if rule is None:
            return False, f"No policy rule for {check_name}"
        if not rule.allowed:
            return False, f"{check_name} not allowed by policy"
        if years_affected > rule.max_years:
            return False, (
                f"years_affected={years_affected} > max_years={rule.max_years}"
            )
        if amount_pct > rule.max_amount_pct:
            return False, (
                f"amount_pct={amount_pct:.2f} > max_allowed={rule.max_amount_pct}"
            )
        if rule.requires_standard and not accounting_standard:
            return False, f"{check_name} requires accounting_standard citation"
        return True, ""


@dataclass(frozen=True)
class Role:
    name: str
    level: int  # higher = more authority


class RoleHierarchy:
    """G2: Role hierarchy — who can approve what."""

    DEFAULT_ROLES = {
        "analyst": Role("analyst", 1),
        "senior_analyst": Role("senior_analyst", 2),
        "controller": Role("controller", 3),
        "cfo": Role("cfo", 4),
    }

    def __init__(self, roles: Optional[dict[str, Role]] = None):
        self._roles = roles or self.DEFAULT_ROLES

    def get(self, name: str) -> Optional[Role]:
        return self._roles.get(name)

    def required_role_for(
        self, amount_impact_usd: float, years_affected: int,
    ) -> Role:
        """Determine required approver level based on impact."""
        if amount_impact_usd > 10_000_000:
            return self._roles["cfo"]
        if years_affected > 2 or amount_impact_usd > 1_000_000:
            return self._roles["controller"]
        return self._roles["senior_analyst"]

    def can_approve(
        self, approver_role_name: str,
        amount_impact_usd: float, years_affected: int,
    ) -> tuple[bool, str]:
        approver = self.get(approver_role_name)
        if approver is None:
            return False, f"Unknown role: {approver_role_name}"
        required = self.required_role_for(amount_impact_usd, years_affected)
        if approver.level < required.level:
            return False, (
                f"{approver_role_name} (level {approver.level}) "
                f"cannot approve — required: {required.name} (level {required.level})"
            )
        return True, ""

    def separation_of_duties(
        self, requester: str, approver: str,
    ) -> tuple[bool, str]:
        if requester.strip().lower() == approver.strip().lower():
            return False, "Requester and approver must be different people"
        return True, ""
