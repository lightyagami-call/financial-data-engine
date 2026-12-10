"""Grain model tests — doc §4.2."""

from datetime import date
import pytest
from pydantic import ValidationError

from src.fde.grains.ledger import LedgerLine


def test_valid_ledger_line():
    line = LedgerLine(
        entity="ACME_IN", period=date(2024, 3, 31),
        account_code="4000", amount_minor=125000,
        measure_type="flow", source_row=12,
    )
    assert line.amount_minor == 125000
    assert line.measure_type == "flow"


def test_negative_amount_allowed():
    line = LedgerLine(
        entity="ACME_IN", period=date(2024, 3, 31),
        account_code="5000", amount_minor=-5000,
        measure_type="flow", source_row=1,
    )
    assert line.amount_minor == -5000


def test_float_amount_rejected():
    with pytest.raises(ValidationError, match="must be int"):
        LedgerLine(
            entity="ACME", period=date(2024, 1, 1), account_code="4000",
            amount_minor=12.50, measure_type="flow", source_row=1,
        )


def test_invalid_measure_type_rejected():
    with pytest.raises(ValidationError):
        LedgerLine(
            entity="ACME", period=date(2024, 1, 1), account_code="4000",
            amount_minor=100, measure_type="something", source_row=1,
        )


def test_frozen_model_rejects_mutation():
    line = LedgerLine(
        entity="ACME", period=date(2024, 1, 1), account_code="4000",
        amount_minor=100, measure_type="flow", source_row=1,
    )
    with pytest.raises(ValidationError):
        line.amount_minor = 200


def test_source_row_must_be_positive():
    with pytest.raises(ValidationError):
        LedgerLine(
            entity="ACME", period=date(2024, 1, 1), account_code="4000",
            amount_minor=100, measure_type="flow", source_row=0,
        )
