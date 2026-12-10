"""
ReaderStrategy + HeaderDetection — 6-layer confidence architecture.
Mirrors the fuzzy matching philosophy: deterministic > heuristic > quarantine > fail loud.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Union


class Confidence(str, Enum):
    HIGH = "high"       # explicit / expected_columns match
    MEDIUM = "medium"   # multi-sheet probe / heuristic / ambiguous resolved
    LOW = "low"         # headerless detected — quarantine needed
    NONE = "none"       # nothing worked — fail loud


class ReaderError(Exception):
    """Raised when header detection cannot proceed (no silent guesses)."""


@dataclass
class ReaderStrategy:
    """Configure how the reader detects header row and sheet."""

    # Layer 1: escape hatch
    explicit_header_row: Optional[int] = None
    explicit_sheet: Optional[Union[str, int]] = None

    # Layer 2: hint (deterministic)
    expected_columns: Optional[list[str]] = None

    # Layer 3: multi-sheet
    probe_all_sheets: bool = True

    # Layer 4: heuristic
    heuristic_lookahead: int = 10
    heuristic_min_string_ratio: float = 0.6

    # Layer 5: headerless
    allow_headerless: bool = True

    # Gate
    min_confidence_to_proceed: Confidence = Confidence.MEDIUM


@dataclass
class HeaderDetection:
    """Result of 6-layer header detection."""
    header_row: Optional[int]         # None if headerless
    sheet_name: str
    sheet_index: int
    confidence: Confidence
    reason: str
    candidates: list[dict] = field(default_factory=list)
