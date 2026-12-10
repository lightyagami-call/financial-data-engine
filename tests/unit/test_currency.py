"""Currency parsing tests — 6 currencies, 3 decimal styles."""
import pytest
from src.fde.currency import (
    CurrencyContext, detect_currency, detect_scale,
    detect_decimal_style, parse_amount,
)


# --- Detection ---
def test_detect_currency_from_title():
    assert detect_currency("P&L in million USD") == "USD"
    assert detect_currency("All amounts in INR") == "INR"
    assert detect_currency("Revenue (€ thousands)") == "EUR"


def test_detect_currency_from_symbol():
    assert detect_currency("₹ 12 lakh") == "INR"
    assert detect_currency("$ 1,234") == "USD"


def test_detect_scale():
    assert detect_scale("in thousands") == 1000
    assert detect_scale("in millions") == 1_000_000
    assert detect_scale("all amounts in lakh") == 100_000
    assert detect_scale("crore basis") == 10_000_000


def test_detect_decimal_style():
    assert detect_decimal_style("1,234.56") == "western"
    assert detect_decimal_style("1,23,456.78") == "indian"
    assert detect_decimal_style("1.234,56") == "european"


# --- Parse: USD (2 decimals) ---
def test_usd_basic():
    ctx = CurrencyContext.from_config("USD")
    assert parse_amount("1,234.56", ctx) == 123456


def test_usd_dollar_sign():
    ctx = CurrencyContext.from_config("USD")
    assert parse_amount("$1,000", ctx) == 100000


def test_usd_negative_paren():
    ctx = CurrencyContext.from_config("USD")
    assert parse_amount("(500)", ctx) == -50000


def test_usd_in_millions():
    ctx = CurrencyContext.from_config("USD", scale=1_000_000)
    assert parse_amount("31.856", ctx) == 3_185_600_000  # $31.856M = 3.1856B cents


# --- Parse: INR (2 decimals, lakh/crore) ---
def test_inr_lakh():
    ctx = CurrencyContext.from_config("INR", decimal_style="indian")
    assert parse_amount("12 lakh", ctx) == 120_000_000  # 12 lakh rupees = 12,00,000 rupees = 120M paise


def test_inr_crore():
    ctx = CurrencyContext.from_config("INR", decimal_style="indian")
    assert parse_amount("1.5 crore", ctx) == 1_500_000_000


def test_inr_indian_comma():
    ctx = CurrencyContext.from_config("INR", decimal_style="indian")
    assert parse_amount("1,23,456.78", ctx) == 12_345_678  # 1,23,456.78 rupees = 12,345,678 paise


# --- Parse: EUR (European decimal style) ---
def test_eur_german_style():
    ctx = CurrencyContext.from_config("EUR", decimal_style="european")
    assert parse_amount("1.234,56", ctx) == 123456  # 1,234.56 euros = 123,456 cents


# --- Parse: JPY (0 decimals — no minor unit) ---
def test_jpy_no_decimals():
    ctx = CurrencyContext.from_config("JPY")
    assert parse_amount("5000", ctx) == 5000  # ¥5000 = 5000 yen (no minor unit)
    assert parse_amount("¥12,345", ctx) == 12345


# --- Parse: KWD (3 decimals) ---
def test_kwd_three_decimals():
    ctx = CurrencyContext.from_config("KWD")
    assert parse_amount("1.234", ctx) == 1234  # 1.234 dinar = 1234 fils


# --- Errors ---
def test_unparseable_raises():
    ctx = CurrencyContext.from_config("USD")
    with pytest.raises(ValueError):
        parse_amount("#REF!", ctx)
    with pytest.raises(ValueError):
        parse_amount("nonsense", ctx)
