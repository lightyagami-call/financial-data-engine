"""
Seeded synthetic injector — doc §5.1, §5.2.
Known truth ke saath messy Excel files generate karta hai.
Deterministic: same seed -> same file.
"""

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional
from openpyxl import Workbook


ExpectedKind = Literal["resolved", "quarantined", "needs_approval"]


@dataclass
class TruthRow:
    source_row: int
    raw_label: str
    raw_amount: Any
    expected_kind: ExpectedKind
    expected_account: Optional[str] = None
    expected_amount_minor: Optional[int] = None
    expected_reason: Optional[str] = None
    injected_mess: str = "clean"


LABEL_POOL = {
    "exact_revenue": ("Sales", "4000"),
    "exact_cogs":    ("COGS", "5000"),
    "fuzzy_revenue": ("Revenu", "4000"),
    "unresolved":    ("XYZ Random", None),
}

MESS_POOL = {
    "clean_int":      (1000, 1000.00),
    "clean_float":    (1234.56, 1234.56),
    "paren":          ("(500)", -500.00),
    "currency":       ("$1,234.56", 1234.56),
    "lakh":           ("12 lakh", 1_200_000.00),
    "crore":          ("1.5 crore", 15_000_000.00),
    "thousand_suffix": ("5k", 5000.00),
    "ref_error":      ("#REF!", None),
}


def generate_messy_pnl(
    seed: int,
    n_rows: int = 10,
    output_path: Optional[Path] = None,
    only_clean: bool = False,
) -> tuple[Path, list[TruthRow]]:
    rng = random.Random(seed)

    wb = Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws.append([f"P&L Statement - Synthetic Seed {seed}"])
    ws.append(["Account", "Amount"])

    label_keys = list(LABEL_POOL.keys())
    mess_keys = list(MESS_POOL.keys())
    if only_clean:
        label_keys = ["exact_revenue", "exact_cogs"]
        mess_keys = ["clean_int"]

    header_rows = 2  # title + header
    truths: list[TruthRow] = []

    for i in range(n_rows):
        label_key = rng.choice(label_keys)
        mess_key = rng.choice(mess_keys)

        # Disambiguate ref_error -> force exact label
        if mess_key == "ref_error":
            label_key = "exact_revenue"

        raw_label, expected_account = LABEL_POOL[label_key]
        raw_amount, expected_clean = MESS_POOL[mess_key]

        ws.append([raw_label, raw_amount])
        excel_row = i + 1 + header_rows

        if mess_key == "ref_error":
            kind, reason = "quarantined", "data_error"
            expected_amount_minor = None
            expected_account_final = None
        elif label_key == "unresolved":
            kind, reason = "quarantined", "unresolved"
            expected_amount_minor = None
            expected_account_final = None
        elif label_key == "fuzzy_revenue":
            kind, reason = "needs_approval", "needs_approval"
            expected_amount_minor = int(round(expected_clean * 100))
            expected_account_final = expected_account
        else:  # exact
            kind, reason = "resolved", None
            expected_amount_minor = int(round(expected_clean * 100))
            expected_account_final = expected_account

        truths.append(TruthRow(
            source_row=excel_row,
            raw_label=raw_label,
            raw_amount=raw_amount,
            expected_kind=kind,
            expected_account=expected_account_final,
            expected_amount_minor=expected_amount_minor,
            expected_reason=reason,
            injected_mess=mess_key,
        ))

    path = output_path or Path(f"/tmp/messy_pnl_seed_{seed}.xlsx")
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path, truths
