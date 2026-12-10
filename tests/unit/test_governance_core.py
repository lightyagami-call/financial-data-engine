"""G1-G3-G6 governance tests."""
from pathlib import Path

import pytest

from src.fde.governance.policy import WaiverPolicy, RoleHierarchy
from src.fde.governance.workflow import (
    WaiverWorkflow, WaiverState, WorkflowError,
)
from src.fde.governance.audit import GovernanceAuditLog


POLICY_PATH = Path("config/governance/waiver_policy.yaml")


@pytest.fixture
def policy():
    return WaiverPolicy.from_yaml(POLICY_PATH)


@pytest.fixture
def roles():
    return RoleHierarchy()


# --- G1 Policy ---

def test_policy_loads(policy):
    assert policy.get_rule("cross_statement_cash") is not None
    assert policy.get_rule("cf_math") is not None


def test_policy_balance_identity_never(policy):
    assert policy.is_never_waivable("balance_identity") is True


def test_policy_section_map_never(policy):
    assert policy.is_never_waivable("section_map") is True


def test_policy_valid_proposal(policy):
    ok, reason = policy.validate_proposal(
        "cross_statement_cash", years_affected=3,
        amount_pct=2.5, accounting_standard="ASU 2016-18",
    )
    assert ok is True
    assert reason == ""


def test_policy_rejects_too_many_years(policy):
    ok, reason = policy.validate_proposal(
        "cross_statement_cash", years_affected=10,
        amount_pct=2.5, accounting_standard="ASU 2016-18",
    )
    assert ok is False
    assert "max_years" in reason


def test_policy_rejects_high_amount(policy):
    ok, reason = policy.validate_proposal(
        "cross_statement_cash", years_affected=3,
        amount_pct=10.0, accounting_standard="ASU 2016-18",
    )
    assert ok is False
    assert "amount_pct" in reason


def test_policy_requires_standard(policy):
    ok, reason = policy.validate_proposal(
        "cf_math", years_affected=1, amount_pct=1.0,
        accounting_standard=None,
    )
    assert ok is False
    assert "accounting_standard" in reason


# --- G2 Roles ---

def test_role_hierarchy_lookup(roles):
    assert roles.get("cfo").level == 4
    assert roles.get("analyst").level == 1


def test_required_role_small_amount(roles):
    required = roles.required_role_for(amount_impact_usd=50_000, years_affected=1)
    assert required.name == "senior_analyst"


def test_required_role_high_amount(roles):
    required = roles.required_role_for(amount_impact_usd=50_000_000, years_affected=1)
    assert required.name == "cfo"


def test_required_role_multi_year(roles):
    required = roles.required_role_for(amount_impact_usd=500_000, years_affected=3)
    assert required.name == "controller"


def test_roles_can_approve(roles):
    ok, _ = roles.can_approve("controller", amount_impact_usd=2_000_000, years_affected=2)
    assert ok is True


def test_roles_cannot_approve(roles):
    ok, reason = roles.can_approve("analyst", amount_impact_usd=50_000_000, years_affected=1)
    assert ok is False
    assert "cannot approve" in reason


def test_separation_of_duties(roles):
    ok, _ = roles.separation_of_duties("alice", "bob")
    assert ok is True


def test_separation_of_duties_fails_same_person(roles):
    ok, reason = roles.separation_of_duties("alice", "Alice")
    assert ok is False
    assert "different" in reason


# --- G3 Workflow ---

def test_workflow_happy_path():
    w = WaiverWorkflow(waiver_id="w1")
    w.transition(WaiverState.PENDING_REVIEW, "alice")
    w.transition(WaiverState.APPROVED, "bob")
    w.transition(WaiverState.ACTIVE, "system")
    assert w.current_state == WaiverState.ACTIVE


def test_workflow_illegal_transition_rejected():
    w = WaiverWorkflow(waiver_id="w1")
    with pytest.raises(WorkflowError, match="Illegal transition"):
        w.transition(WaiverState.ACTIVE, "system")  # draft → active illegal


def test_workflow_terminal_state():
    w = WaiverWorkflow(waiver_id="w1")
    w.transition(WaiverState.PENDING_REVIEW, "alice")
    w.transition(WaiverState.REJECTED, "bob")
    assert w.is_terminal() is True


def test_workflow_rejected_to_active_fails():
    w = WaiverWorkflow(waiver_id="w1")
    w.transition(WaiverState.PENDING_REVIEW, "alice")
    w.transition(WaiverState.REJECTED, "bob")
    with pytest.raises(WorkflowError):
        w.transition(WaiverState.ACTIVE, "system")


def test_workflow_records_audit_trail():
    w = WaiverWorkflow(waiver_id="w1")
    w.transition(WaiverState.PENDING_REVIEW, "alice")
    w.transition(WaiverState.APPROVED, "bob", reason="LGTM")
    assert len(w.transitions) == 2
    assert w.transitions[1].reason == "LGTM"


# --- G6 Audit ---

def test_audit_append(tmp_path):
    log = GovernanceAuditLog(tmp_path / "audit.jsonl")
    h1 = log.append("created", "w1", "alice")
    h2 = log.append("approved", "w1", "bob")
    assert h1 != h2
    assert len(h1) == 64  # sha256 hex


def test_audit_chain_valid(tmp_path):
    log = GovernanceAuditLog(tmp_path / "audit.jsonl")
    log.append("created", "w1", "alice")
    log.append("approved", "w1", "bob")
    ok, msg = log.verify_chain()
    assert ok is True
    assert "valid" in msg


def test_audit_chain_broken_on_tamper(tmp_path):
    log = GovernanceAuditLog(tmp_path / "audit.jsonl")
    log.append("created", "w1", "alice")
    log.append("approved", "w1", "bob")
    # Tamper line 1
    lines = log.path.read_text().splitlines()
    import json
    e = json.loads(lines[0])
    e["actor"] = "HACKER"
    lines[0] = json.dumps(e)
    log.path.write_text("\n".join(lines) + "\n")
    # Verify from fresh log object
    log2 = GovernanceAuditLog(log.path)
    ok, msg = log2.verify_chain()
    assert ok is False
    assert "mismatch" in msg or "tampered" in msg
