"""Interactive cell verifier."""
import json
import sys
from pathlib import Path

plan_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
if not plan_path or not plan_path.exists():
    print("Usage: python dev/verify_golden_sample.py <plan.json>")
    sys.exit(1)

plan = json.loads(plan_path.read_text())
cells = plan["cells"]
print(f"Run: {plan['run_id']}")
print(f"Cells: {len(cells)}")
print("Commands: [c]orrect / [w]rong / [s]kip / [q]uit")
print()

match = mismatch = skipped = 0
mismatches = []

for i, cell in enumerate(cells, 1):
    print(f"[{i}/{len(cells)}] row={cell['source_row']}  account={cell['account_code']}")
    print(f"    engine={cell['engine_value']:.0f}  ({', '.join(cell['stratum'][:3])})")
    cmd = input("    -> ").strip().lower()
    if cmd == "q":
        break
    elif cmd == "c":
        match += 1
    elif cmd == "s":
        skipped += 1
    elif cmd == "w":
        val = input("    actual: ").strip()
        mismatch += 1
        mismatches.append({**cell, "verified": float(val) if val else None})
    print()

print("\n=== SUMMARY ===")
print(f"Match    : {match}")
print(f"Mismatch : {mismatch}")
print(f"Skipped  : {skipped}")
if mismatches:
    print("\nMismatches:")
    for m in mismatches[:20]:
        print(f"  row {m['source_row']}: {m['engine_value']:.0f} -> {m.get('verified')}")

Path("outputs/verification_results.json").write_text(
    json.dumps({"match": match, "mismatch": mismatch,
                "skipped": skipped, "mismatches": mismatches}, indent=2)
)
print("\nSaved: outputs/verification_results.json")
