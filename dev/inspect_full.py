import sys
from pathlib import Path
from openpyxl import load_workbook

path = Path(sys.argv[1])
wb = load_workbook(path, data_only=True)
for idx, name in enumerate(wb.sheetnames):
    ws = wb[name]
    print(f"[{idx}] '{name}'  rows={ws.max_row} cols={ws.max_column}")
    for r in range(1, min(ws.max_row + 1, 45)):
        row = []
        for c in range(1, ws.max_column + 1):
            v = ws.cell(row=r, column=c).value
            row.append("." if v is None else str(v)[:18])
        # strip trailing dots
        while row and row[-1] == ".":
            row.pop()
        print(f"  r{r:>2}: " + " | ".join(row))
    print()
