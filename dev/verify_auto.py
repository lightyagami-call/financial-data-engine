import json
from pathlib import Path
import polars as pl

plan = json.loads(Path("outputs/cocacola_pl_v10/golden_sample_plan.json").read_text())
src = pl.read_excel("data/raw/coca_cola_pnl_long.xlsx").with_row_index("src_row", offset=2)

match = mismatch = 0
mismatches = []

for i, cell in enumerate(plan["cells"], 1):
    row = cell["source_row"]
    s = src.filter(pl.col("src_row") == row).row(0, named=True)
    actual = float(s["Amount"])
    engine_dollars = cell["engine_value"] / 100
    if abs(actual - engine_dollars) < 1:
        match += 1
    else:
        mismatch += 1
        mismatches.append({"row": row, "source": actual, "engine": engine_dollars,
                           "account": s["Account"], "period": str(s["Period"])})
        print(f"[{i}/158] MISMATCH row={row}  {s['Account'][:35]}  {s['Period']}")
        print(f"         source={actual:,.0f}  engine={engine_dollars:,.0f}")

print(f"\n=== SUMMARY ===")
print(f"Match    : {match}/158")
print(f"Mismatch : {mismatch}/158")

Path("outputs/verification_results.json").write_text(
    json.dumps({"match": match, "mismatch": mismatch, "mismatches": mismatches}, indent=2)
)
print("\nSaved: outputs/verification_results.json")
