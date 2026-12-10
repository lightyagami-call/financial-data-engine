"""Currency-aware amount parsing — handles multi-currency files."""
import re
from dataclasses import dataclass
from typing import Optional


CURRENCY_MINOR_UNITS = {
    "USD": 2, "INR": 2, "EUR": 2, "GBP": 2, "AUD": 2, "CAD": 2, "SGD": 2,
    "JPY": 0, "KRW": 0,                      # no minor unit
    "KWD": 3, "BHD": 3, "OMR": 3, "JOD": 3,  # 3 decimal places
}

CURRENCY_SYMBOLS = {
    "$": "USD", "₹": "INR", "€": "EUR", "£": "GBP",
    "¥": "JPY", "₩": "KRW", "د.ك": "KWD",
}

SCALE_KEYWORDS = {
    "thousand": 1_000, "thousands": 1_000, "k": 1_000,
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
    "million": 1_000_000, "millions": 1_000_000, "m": 1_000_000, "mn": 1_000_000,
    "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000,
    "billion": 1_000_000_000, "billions": 1_000_000_000, "bn": 1_000_000_000,
}


@dataclass
class CurrencyContext:
    """Per-file currency context — how to interpret amounts."""
    currency: str         # ISO 4217
    minor_unit: int       # 0 (JPY), 2 (USD), 3 (KWD)
    scale: float          # 1, 1000, 1M, etc. (from title "in millions")
    decimal_style: str    # "western" | "indian" | "european"

    @classmethod
    def from_config(cls, currency: str = "USD", scale: float = 1.0,
                    decimal_style: str = "western"):
        return cls(
            currency=currency,
            minor_unit=CURRENCY_MINOR_UNITS.get(currency, 2),
            scale=scale,
            decimal_style=decimal_style,
        )

    def to_minor(self, amount_major: float) -> int:
        """Major units (dollars) -> minor units (cents/fils/yen)."""
        scaled = amount_major * self.scale
        factor = 10 ** self.minor_unit
        return int(round(scaled * factor))


def detect_currency(text: str) -> Optional[str]:
    """Detect ISO currency code from text (symbol, name, or ISO code)."""
    if not text:
        return None
    upper = text.upper()
    # ISO code wins
    for code in CURRENCY_MINOR_UNITS:
        if re.search(r"\b" + code + r"\b", upper):
            return code
    # Symbol fallback
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            return code
    return None


def detect_scale(text: str) -> Optional[float]:
    """Detect scale from title row ('in thousands', 'in million USD')."""
    if not text:
        return None
    text_lower = text.lower()
    for keyword, scale in SCALE_KEYWORDS.items():
        if re.search(r"\b" + keyword + r"\b", text_lower):
            return scale
    return None


def detect_decimal_style(sample: str) -> str:
    """
    Western: 1,234.56  | Indian: 1,23,456.78  | European: 1.234,56
    """
    if not sample:
        return "western"
    # European: dots as thousands, comma as decimal
    if re.search(r"\d{1,3}(\.\d{3})+(,\d+)?", sample):
        return "european"
    # Indian: 1,23,456 (groups of 2 after first group)
    if re.search(r"\d{1,2},\d{2},\d{3}", sample):
        return "indian"
    return "western"


def parse_amount(raw, ctx: CurrencyContext) -> int:
    """
    Parse any format -> minor units according to currency context.
    Handles: '(500)', '$1,234.56', '12 lakh', '1.234,56' (EU), '#REF!'
    """
    if raw is None:
        raise ValueError("amount is None")
    if isinstance(raw, (int, float)):
        return ctx.to_minor(float(raw))

    s = str(raw).strip()
    if not s or s.startswith("#"):  # #REF!, #N/A
        raise ValueError(f"unparseable: {raw!r}")

    # Negative patterns
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1].strip()
    elif s.startswith("-"):
        negative = True
        s = s[1:].strip()

    # Strip currency symbols
    for sym in CURRENCY_SYMBOLS:
        s = s.replace(sym, "")
    s = s.strip()

    # Detect scale suffix
    scale_from_suffix = 1.0
    for keyword, scale in SCALE_KEYWORDS.items():
        m = re.match(rf"^([\d.,]+)\s*{keyword}\s*$", s.lower())
        if m:
            s = m.group(1)
            scale_from_suffix = scale
            break

    # Normalize decimal by style
    if ctx.decimal_style == "european":
        # 1.234,56 -> 1234.56
        s = s.replace(".", "").replace(",", ".")
    else:
        # western or indian: comma is thousand separator
        s = s.replace(",", "")

    try:
        value = float(s)
    except ValueError as e:
        raise ValueError(f"unparseable: {raw!r} -> {s!r}") from e

    if negative:
        value = -value
    value *= scale_from_suffix
    return ctx.to_minor(value)
