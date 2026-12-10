from pathlib import Path
import pytest
from src.fde.config import CoaConfig, CoaAccount, CoaRule, load_coa


def _valid():
    return CoaConfig(
        version="1.0.0", source="test",
        accounts=[
            CoaAccount(code="4000", name="Revenue", aliases=["Sales"], normal_balance="credit", account_class="revenue"),
            CoaAccount(code="5000", name="COGS", aliases=["COGS"], normal_balance="debit", account_class="expense"),
        ],
        rules=[CoaRule(pattern="^revenue.*", code="4000")],
    )


def test_valid_coa():
    assert len(_valid().accounts) == 2


def test_duplicate_codes():
    with pytest.raises(Exception, match="Duplicate codes"):
        CoaConfig(version="1", source="t", accounts=[
            CoaAccount(code="4000", name="A", normal_balance="credit"),
            CoaAccount(code="4000", name="B", normal_balance="credit"),
        ])


def test_unknown_rule_code():
    with pytest.raises(Exception, match="unknown code"):
        CoaConfig(version="1", source="t",
                  accounts=[CoaAccount(code="4000", name="A", normal_balance="credit")],
                  rules=[CoaRule(pattern="^x", code="9999")])


def test_duplicate_aliases():
    with pytest.raises(Exception, match="Duplicate aliases"):
        CoaConfig(version="1", source="t", accounts=[
            CoaAccount(code="4000", name="A", aliases=["Sales", "sales"], normal_balance="credit"),
        ])


def test_load_real_coca():
    p = Path("config/coa/coca_cola_v1.json")
    c = load_coa(p)
    assert c.version == "1.0.0"
    assert len(c.accounts) == 17
    assert len(c.rules) == 7


def test_to_entries():
    assert len(_valid().to_entries()) == 2


def test_normal_balance_is_required():
    """A silent default of 'credit' mislabelled every expense in the old configs."""
    with pytest.raises(Exception):
        CoaAccount(code="6000", name="Rent")


def test_expense_cannot_be_credit_normal():
    with pytest.raises(Exception, match="must have normal_balance 'debit'"):
        CoaAccount(code="6000", name="Rent", account_class="expense", normal_balance="credit")


def test_all_shipped_coas_are_consistent():
    import glob
    for f in glob.glob("config/coa/*.json"):
        load_coa(f)   # validator rejects class/normal_balance contradictions
