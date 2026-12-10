"""G5 + G7 + G8 + G9 tests — conflicts, expiry, revocation, metrics."""
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.fde.governance.registry import (
    WaiverRegistry, RegisteredWaiver,
    load_registry_from_json,
)
from src.fde.governance.revocation import (
    RevocationService, RevocationError,
)


def _waiver(**kwargs):
    defaults = dict(
        waiver_id="w1",
        check_name="cross_statement_cash",
        entity="APPLE_INC",
        fiscal_years=[2019, 2020],
        approved_at=date.today(),
        last_reviewed_at=date.today(),
        approved_by="controller",
    )
    defaults.update(kwargs)
    return RegisteredWaiver(**defaults)


# --- G5: Conflicts ---

def test_no_conflict_different_checks():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", check_name="cross_statement_cash"),
        _waiver(waiver_id="w2", check_name="cf_math"),
    ])
    assert len(reg.detect_conflicts()) == 0


def test_no_conflict_different_entities():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", entity="A", fiscal_years=[2019]),
        _waiver(waiver_id="w2", entity="B", fiscal_years=[2019]),
    ])
    assert len(reg.detect_conflicts()) == 0


def test_no_conflict_no_year_overlap():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", fiscal_years=[2019, 2020]),
        _waiver(waiver_id="w2", fiscal_years=[2021, 2022]),
    ])
    assert len(reg.detect_conflicts()) == 0


def test_conflict_detected():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", fiscal_years=[2019, 2020]),
        _waiver(waiver_id="w2", fiscal_years=[2020, 2021]),
    ])
    conflicts = reg.detect_conflicts()
    assert len(conflicts) == 1
    assert conflicts[0].overlapping_years == [2020]


def test_load_and_validate_fails_on_conflict():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", fiscal_years=[2019]),
        _waiver(waiver_id="w2", fiscal_years=[2019]),
    ])
    valid, msg = reg.load_and_validate()
    assert valid is False
    assert "conflict" in msg.lower() or "w1 vs w2" in msg


# --- G7: Expiry ---

def test_overdue_review_detected():
    old = date.today() - timedelta(days=200)  # > 90 days for cross_statement_cash
    reg = WaiverRegistry(waivers=[
        _waiver(last_reviewed_at=old, approved_at=old),
    ])
    overdue = reg.get_overdue_reviews()
    assert len(overdue) == 1


def test_not_overdue_recent_review():
    reg = WaiverRegistry(waivers=[_waiver(last_reviewed_at=date.today())])
    assert len(reg.get_overdue_reviews()) == 0


def test_expired_waiver_detected():
    reg = WaiverRegistry(waivers=[
        _waiver(expires_at=date.today() - timedelta(days=1)),
    ])
    assert len(reg.get_expired()) == 1


def test_near_expiry_detected():
    reg = WaiverRegistry(waivers=[
        _waiver(expires_at=date.today() + timedelta(days=15)),
    ])
    near = reg.get_near_expiry(within_days=30)
    assert len(near) == 1


def test_near_expiry_filters_out_far():
    reg = WaiverRegistry(waivers=[
        _waiver(expires_at=date.today() + timedelta(days=60)),
    ])
    assert len(reg.get_near_expiry(within_days=30)) == 0


# --- G8: Revocation ---

def test_revoke_expired_safe():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", expires_at=date.today() - timedelta(days=1)),
    ])
    svc = RevocationService(reg)
    impact = svc.simulate_revoke("w1")
    assert impact.risk_level == "safe"
    revoked = svc.revoke("w1", "controller", "expired")
    assert len(reg.waivers) == 0


def test_revoke_active_blocked_without_force():
    reg = WaiverRegistry(waivers=[_waiver(waiver_id="w1")])
    svc = RevocationService(reg)
    impact = svc.simulate_revoke("w1")
    assert impact.risk_level in ("risky", "blocked")
    with pytest.raises(RevocationError):
        svc.revoke("w1", "controller", "test")


def test_revoke_active_force_succeeds():
    reg = WaiverRegistry(waivers=[_waiver(waiver_id="w1")])
    svc = RevocationService(reg)
    revoked = svc.revoke("w1", "controller", "force test", force=True)
    assert revoked.waiver_id == "w1"
    assert len(reg.waivers) == 0


def test_revoke_unknown_raises():
    reg = WaiverRegistry()
    svc = RevocationService(reg)
    with pytest.raises(RevocationError, match="not found"):
        svc.revoke("nonexistent", "controller", "test")


# --- G9: Metrics ---

def test_metrics_empty():
    reg = WaiverRegistry()
    m = reg.metrics()
    assert m["total_active"] == 0
    assert m["expired_count"] == 0
    assert m["conflict_count"] == 0


def test_metrics_counts():
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", check_name="cross_statement_cash", entity="A"),
        _waiver(waiver_id="w2", check_name="cross_statement_cash", entity="B",
                fiscal_years=[2021]),
        _waiver(waiver_id="w3", check_name="cf_math", entity="A",
                fiscal_years=[2022]),
    ])
    m = reg.metrics()
    assert m["total_active"] == 3
    assert m["by_check"]["cross_statement_cash"] == 2
    assert m["by_check"]["cf_math"] == 1
    assert m["by_entity"]["A"] == 2


def test_metrics_expired_and_overdue():
    old = date.today() - timedelta(days=200)
    reg = WaiverRegistry(waivers=[
        _waiver(waiver_id="w1", expires_at=date.today() - timedelta(days=1)),
        _waiver(waiver_id="w2", last_reviewed_at=old, approved_at=old,
                fiscal_years=[2023]),
    ])
    m = reg.metrics()
    assert m["expired_count"] == 1
    assert m["overdue_review_count"] == 1


# --- Loader compatibility ---

def test_load_from_existing_cf_waivers():
    """Load existing config/cf_waivers.json through governance layer."""
    path = Path("config/cf_waivers.json")
    if not path.exists():
        pytest.skip("No cf_waivers.json")
    reg = load_registry_from_json(path)
    assert isinstance(reg, WaiverRegistry)
    # May have 0 or more; must not crash


def test_load_missing_file():
    reg = load_registry_from_json(Path("/nonexistent/x.json"))
    assert reg.waivers == []
