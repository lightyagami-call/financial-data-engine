"""Run control totals for all 3 files."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.fde.validation.control_totals import (
    load_waivers, apply_waivers,
    check_finch_000_total_column,
    check_finch_125_aggregate,
    check_coca_cola_reconciliation,
)


def main():
    print("=" * 60)
    print("CONTROL TOTALS — 3 FILES")
    print("=" * 60)
    print()

    # Finch_000
    print("[1/3] Finch_000 Income Statement — TOTAL = LowRent + Voucher + CFP")
    r1 = check_finch_000_total_column(Path("data/raw/finch/finch_000.xlsx"))
    print(f"      {r1.passed}/{r1.total} passed ({r1.pass_rate():.1%})")
    for c in r1.checks[:3]:
        print(f"      {'✓' if c.passed else '✗'} {c.identifier}: {c.source_total:.0f} vs {c.computed_total:.0f}")
    print()

    # Finch_125
    print("[2/3] Finch_125 — Aggregate = 2021+2022+2023")
    r2 = check_finch_125_aggregate(Path("data/raw/finch/finch_125.xlsx"))
    print(f"      {r2.passed}/{r2.total} passed ({r2.pass_rate():.1%})")
    for c in r2.checks[:3]:
        print(f"      {'✓' if c.passed else '✗'} {c.identifier}: {c.source_total:.4f} vs {c.computed_total:.4f}")
    print()

    # Coca-Cola
    print("[3/3] Coca-Cola — Subtotal formulas")
    r3 = check_coca_cola_reconciliation(Path("outputs/cocacola_pl_v10/ledger.parquet"))
    print(f"      {r3.passed}/{r3.total} passed ({r3.pass_rate():.1%})")
    for c in r3.checks[:3]:
        print(f"      {'✓' if c.passed else '✗'} {c.check_name} @ {c.identifier}: {c.source_total:.0f} vs {c.computed_total:.0f}")
    print()

    waivers = load_waivers(Path("config/control_total_waivers.json"))
    apply_waivers(r1, waivers)
    apply_waivers(r2, waivers)
    apply_waivers(r3, waivers)

    print("=" * 60)
    total = r1.total + r2.total + r3.total
    passed = r1.passed + r2.passed + r3.passed
    print(f"OVERALL: {passed}/{total} control total checks passed ({passed/total:.1%})")
    print("=" * 60)


if __name__ == "__main__":
    main()
