import sys
from pathlib import Path
from openpyxl import load_workbook

if len(sys.argv) < 2:
    print("Usage: python dev/inspect_any.py <file.xlsx>")
    sys.exit(1)

path = Path(sys.argv[1])
if not path.exists():
    print(f"NOT FOUND: {path}")
    sys.exit(1)

wb = load_workbook(path, data_only=True)
print(f"File : {path.name}  ({path.stat().st_size / 1024:.0f} KB)")
print(f"Sheets: {wb.sheetnames}")
for idx, name in enumerate(wb.sheetnames):
    ws = wb[name]
    print(f"\n[{idx}] '{name}'  rows={ws.max_row} cols={ws.max_column} merged={len(ws.merged_cells.ranges)}")
    for row_idx, row in enumerate(
        ws.iter_rows(min_row=1, max_row=min(12, ws.max_row),
                     max_col=min(10, ws.max_column), values_only=True),
        start=1,
    ):
        cells = [str(c)[:18] if c is not None else "." for c in row]
        print(f"  r{row_idx:>2}: " + " | ".join(cells))
