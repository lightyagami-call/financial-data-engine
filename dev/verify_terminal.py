"""Terminal verifier — source dollars vs engine paise (auto-normalized)."""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import polars as pl

plan_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
if not plan_path or not plan_path.exists():
    print("Usage: python dev/verify_terminal.py <plan.json>")
    sys.exit(1)

plan = json.loads(plan_path.read_text())
cells = plan["cells"]

# Excel: row 1 = header, row 2 = first data -> offset=2
src = pl.read_excel("data/raw/coca_cola_pnl_long.xlsx")
src = src.with_row_index("src_row", offset=2)

match = mismatch = skipped = 0
mismatches = []

print(f"Run: {plan['run_id']}")
print(f"Cells: {len(cells)}")
print("Engine stored in paise (minor units). Source in dollars.")
print("Comparison: engine_paise / 100 == source_dollars")
print("Commands: [c]orrect / [w]rong / [s]kip / [q]uit")
print()

for i, cell in enumerate(cells, 1):
    row = cell["source_row"]
    src_rows = src.filter(pl.col("src_row") == row)
    if src_rows.height == 0:
        print(f"[{i}/{len(cells)}] row={row} — NOT FOUND")
        skipped += 1
        continue
    s = src_rows.row(0, named=True)
    actual_dollars = float(s["Amount"])
    engine_paise = cell["engine_value"]
    engine_dollars = engine_paise / 100

    flag = "OK" if abs(actual_dollars - engine_dollars) < 1 else "XX"

    print(f"[{i}/{len(cells)}] [{flag}]  row={row}  {s['Account'][:40]:<40}  {s['Period']}")
    print(f"        source  = {actual_dollars:>20,.0f}  (dollars)")
    print(f"        engine  = {engine_paise:>20,.0f}  (paise)")
    print(f"        engine/100 = {engine_dollars:>17,.0f}  (dollars)")
    cmd = input("    [c/w/s/q] -> ").strip().lower()
    if cmd == "q":
        break
    elif cmd == "c":
        match += 1
    elif cmd == "s":
        skipped += 1
    elif cmd == "w":
        mismatch += 1
        mismatches.append({
            "row": row,
            "source_dollars": actual_dollars,
            "engine_dollars": engine_dollars,
        })
    print()

print("\n=== SUMMARY ===")
print(f"Match    : {match}")
print(f"Mismatch : {mismatch}")
print(f"Skipped  : {skipped}")

Path("outputs/verification_results.json").write_text(
    json.dumps({"match": match, "mismatch": mismatch,
                "skipped": skipped, "mismatches": mismatches}, indent=2)
)
print("\nSaved: outputs/verification_results.json")
