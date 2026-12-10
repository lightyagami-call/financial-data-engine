"""Phase 3-6 grain tests — doc §4.2."""

from datetime import date
import pytest
from pydantic import ValidationError

from src.fde.grains import JournalLine, CustomerPeriod, PlanLine, InvoiceLine


# --- Journal ---
def test_valid_journal_debit():
    j = JournalLine(entity="ACME", entry_id="E1", posting_date=date(2024, 1, 15),
                    account_code="1000", debit_minor=5000, credit_minor=0, source_row=1)
    assert j.debit_minor == 5000

def test_journal_both_nonzero_rejected():
    with pytest.raises(ValidationError, match="both non-zero"):
        JournalLine(entity="ACME", entry_id="E1", posting_date=date(2024, 1, 15),
                    account_code="1000", debit_minor=5000, credit_minor=5000, source_row=1)

def test_journal_both_zero_rejected():
    with pytest.raises(ValidationError, match="both debit and credit zero"):
        JournalLine(entity="ACME", entry_id="E1", posting_date=date(2024, 1, 15),
                    account_code="1000", debit_minor=0, credit_minor=0, source_row=1)


# --- CustomerPeriod ---
def test_valid_customer_period():
    cp = CustomerPeriod(entity="ACME", customer_key="C_001", period=date(2024, 1, 31),
                        mrr_minor=500000, movement="new", source_row=1)
    assert cp.mrr_minor == 500000

def test_invalid_movement_rejected():
    with pytest.raises(ValidationError):
        CustomerPeriod(entity="ACME", customer_key="C_001", period=date(2024, 1, 31),
                       mrr_minor=500000, movement="paused", source_row=1)   # 'flat'/'reactivation' became valid in contract 1.2

def test_flat_and_reactivation_are_valid_movements():
    for mv in ("flat", "reactivation"):
        assert CustomerPeriod(entity="ACME", customer_key="C_001", period=date(2024, 1, 31),
                              mrr_minor=500000, movement=mv, source_row=1).movement == mv

def test_negative_mrr_rejected():
    with pytest.raises(ValidationError):
        CustomerPeriod(entity="ACME", customer_key="C_001", period=date(2024, 1, 31),
                       mrr_minor=-100, movement="churn", source_row=1)


# --- Plan ---
def test_valid_plan_line():
    p = PlanLine(entity="ACME", scenario="base", period=date(2024, 1, 31),
                 account_code="4000", amount_minor=100000, source_row=1)
    assert p.amount_minor == 100000

def test_plan_negative_amount_allowed():
    p = PlanLine(entity="ACME", scenario="base", period=date(2024, 1, 31),
                 account_code="5000", amount_minor=-5000, source_row=1)
    assert p.amount_minor == -5000


# --- Invoice ---
def test_valid_invoice_line():
    inv = InvoiceLine(entity="ACME", invoice_id="INV_001", customer_key="C_001",
                      issue_date=date(2024, 1, 1), due_date=date(2024, 1, 31),
                      amount_minor=118000, tax_minor=18000, currency="INR",
                      status="sent", source_row=1)
    assert inv.currency == "INR"

def test_invoice_currency_length_enforced():
    with pytest.raises(ValidationError):
        InvoiceLine(entity="ACME", invoice_id="INV_001", customer_key="C_001",
                    issue_date=date(2024, 1, 1), due_date=date(2024, 1, 31),
                    amount_minor=100, tax_minor=0, currency="RUPEE",
                    status="sent", source_row=1)

def test_invoice_due_before_issue_rejected():
    with pytest.raises(ValidationError, match="due_date"):
        InvoiceLine(entity="ACME", invoice_id="INV_001", customer_key="C_001",
                    issue_date=date(2024, 1, 31), due_date=date(2024, 1, 1),
                    amount_minor=100, tax_minor=0, currency="INR",
                    status="sent", source_row=1)

def test_invoice_invalid_status_rejected():
    with pytest.raises(ValidationError):
        InvoiceLine(entity="ACME", invoice_id="INV_001", customer_key="C_001",
                    issue_date=date(2024, 1, 1), due_date=date(2024, 1, 31),
                    amount_minor=100, tax_minor=0, currency="INR",
                    status="refunded", source_row=1)
