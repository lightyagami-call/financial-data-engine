"""Extract all account codes from finch_000 Income Statement."""
from openpyxl import load_workbook

wb = load_workbook("data/raw/finch/finch_000.xlsx", data_only=True)
ws = wb["Income Statement"]

print(f"Sheet: 'Income Statement'  rows={ws.max_row} cols={ws.max_column}")
print()

codes = {}
for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
    if row_idx < 4:  # skip title, header, blank
        continue
    code = row[1] if len(row) > 1 else None
    desc_parts = []
    for idx in (2, 3, 4):
        if idx < len(row) and row[idx]:
            desc_parts.append(str(row[idx]).strip())
    desc = " | ".join(desc_parts)

    if code is None:
        continue
    code_str = str(code).strip()
    # Skip section headers like "REVENUE:", "EXPENSES:"
    if not code_str or ":" in code_str:
        continue
    # Keep only numeric-ish codes
    if not (code_str[0].isdigit() or code_str[0] == "."):
        continue
    if code_str not in codes:
        codes[code_str] = desc

print(f"Found {len(codes)} unique codes:")
print()
for c in sorted(codes, key=lambda x: [int(p) if p.isdigit() else 0 for p in x.split(".")]):
    print(f"  {c:<10}  {codes[c][:70]}")
