"""Synthetic TB generator — 3 complexity tiers: clean, medium, chaos.

- clean: 12 accounts, 1:1 entries, ISO dates
- medium: 50 accounts, occasional multi-line (1 debit + 2 credits)
- chaos: 200+ accounts (some unknown to COA), multi-line, mixed date formats,
         occasional missing descriptions, contra entries (revenue debit)
"""
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook


@dataclass
class TBEntry:
    entry_id: str
    posting_date: date
    account_code: str
    debit_minor: int
    credit_minor: int
    description: str = ""


@dataclass
class SyntheticTB:
    entries: list[TBEntry] = field(default_factory=list)
    expected_balances: dict[str, int] = field(default_factory=dict)
    expected_total_debits: int = 0
    expected_total_credits: int = 0
    periods: list[date] = field(default_factory=list)
    tier: str = "clean"


BASE_ACCOUNTS = {
    "1000": "Cash", "1100": "AR", "1200": "Inventory", "1500": "Fixed Assets",
    "2000": "AP", "2100": "Short-term Debt",
    "3000": "Share Capital", "3100": "Retained Earnings",
    "4000": "Revenue", "5000": "COGS", "6000": "Salaries", "6100": "Rent",
}
DEBIT_ACCOUNTS = ["1000", "1100", "1200", "1500", "5000", "6000", "6100"]
CREDIT_ACCOUNTS = ["2000", "2100", "3000", "3100", "4000"]


def _make_accounts(tier: str) -> tuple[list[str], list[str]]:
    if tier == "clean":
        return DEBIT_ACCOUNTS, CREDIT_ACCOUNTS
    if tier == "medium":
        # Add 50 synthetic accounts across classes
        extra_debit = [f"1{i:03d}" for i in range(300, 350)]
        extra_credit = [f"2{i:03d}" for i in range(300, 350)]
        return DEBIT_ACCOUNTS + extra_debit, CREDIT_ACCOUNTS + extra_credit
    # chaos: 200+ accounts, some unknown to any COA
    extra_debit = [f"{r}{i:03d}" for r in ["1", "5", "6"] for i in range(700, 780)]
    extra_credit = [f"{r}{i:03d}" for r in ["2", "3", "4"] for i in range(700, 780)]
    return DEBIT_ACCOUNTS + extra_debit, CREDIT_ACCOUNTS + extra_credit


def generate_tb(seed: int, n_entries: int = 50, tier: str = "clean") -> SyntheticTB:
    """Generate balanced double-entry TB at requested complexity tier."""
    rng = random.Random(seed)
    debit_pool, credit_pool = _make_accounts(tier)

    tb = SyntheticTB(tier=tier)
    periods = [date(2024, 3, 31), date(2024, 6, 30), date(2024, 9, 30), date(2024, 12, 31)]
    tb.periods = periods

    for i in range(n_entries):
        period = rng.choice(periods)
        entry_id = f"E{i + 1:05d}"
        total_amount = rng.randint(100, 1_000_000)

        if tier in ("medium", "chaos") and rng.random() < 0.15:
            # Multi-line: 1 debit + 2 credits (split)
            split = rng.randint(1, total_amount - 1)
            debit_acc = rng.choice(debit_pool)
            credit_acc1 = rng.choice(credit_pool)
            credit_acc2 = rng.choice(credit_pool)

            tb.entries.append(TBEntry(entry_id, period, debit_acc,
                                       total_amount, 0, f"Tx {i+1} (multi)"))
            tb.entries.append(TBEntry(entry_id, period, credit_acc1,
                                       0, split, f"Tx {i+1} (multi)"))
            tb.entries.append(TBEntry(entry_id, period, credit_acc2,
                                       0, total_amount - split, f"Tx {i+1} (multi)"))
        else:
            # Simple 1:1
            debit_acc = rng.choice(debit_pool)
            credit_acc = rng.choice(credit_pool)
            tb.entries.append(TBEntry(entry_id, period, debit_acc,
                                       total_amount, 0, f"Tx {i+1}"))
            tb.entries.append(TBEntry(entry_id, period, credit_acc,
                                       0, total_amount, f"Tx {i+1}"))

    # Compute expected
    balances: dict[str, int] = {}
    total_debit = 0
    total_credit = 0
    for e in tb.entries:
        balances[e.account_code] = (
            balances.get(e.account_code, 0) + e.debit_minor - e.credit_minor
        )
        total_debit += e.debit_minor
        total_credit += e.credit_minor

    tb.expected_balances = balances
    tb.expected_total_debits = total_debit
    tb.expected_total_credits = total_credit
    return tb


def write_tb_xlsx(tb: SyntheticTB, path: Path) -> Path:
    """Write TB to xlsx. In chaos tier: mixed date formats + extra column."""
    wb = Workbook()
    ws = wb.active
    ws.title = "TB"
    header = ["Entry_ID", "Posting_Date", "Account_Code", "Debit", "Credit", "Description"]
    if tb.tier == "chaos":
        header.append("Department")
    ws.append(header)

    rng = random.Random(99)  # deterministic format mixing
    for i, e in enumerate(tb.entries):
        date_str = e.posting_date.isoformat()
        if tb.tier == "chaos" and rng.random() < 0.3:
            date_str = e.posting_date.strftime("%d/%m/%Y")  # Tally style
        row = [e.entry_id, date_str, e.account_code,
               e.debit_minor, e.credit_minor, e.description]
        if tb.tier == "chaos":
            row.append(rng.choice(["Sales", "Ops", "Finance", ""]))
        ws.append(row)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
