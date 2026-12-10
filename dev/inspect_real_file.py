import sys
from pathlib import Path
from openpyxl import load_workbook

def main():
    if len(sys.argv) < 2:
        print("Usage: python dev/inspect_real_file.py <file.xlsx>")
        sys.exit(1)

    path = Path(sys.argv[1])
    if not path.exists():
        print(f"File not found: {path}")
        sys.exit(1)

    wb = load_workbook(path, data_only=True)
    print(f"File: {path.name}")
    print(f"Size: {path.stat().st_size / 1024:.1f} KB")
    print(f"Sheets: {wb.sheetnames}")
    print()

    for idx, sheet_name in enumerate(wb.sheetnames):
        ws = wb[sheet_name]
        print("=" * 70)
        print(f"SHEET [{idx}]: '{sheet_name}'")
        print(f"  Dimensions: {ws.max_row} rows x {ws.max_column} cols")
        print(f"  Merged cells: {len(ws.merged_cells.ranges)} ranges")
        if ws.merged_cells.ranges:
            sample = [str(mr) for mr in list(ws.merged_cells.ranges)[:5]]
            print(f"  Merged sample: {sample}")
        print()
        print("  First 25 rows (raw):")
        for row_idx, row in enumerate(
            ws.iter_rows(min_row=1, max_row=min(25, ws.max_row),
                         max_col=min(15, ws.max_column), values_only=True),
            start=1,
        ):
            cells = []
            for c in row:
                if c is None:
                    cells.append(".")
                else:
                    s = str(c).strip()
                    cells.append(s[:18] if len(s) <= 18 else s[:15] + "..")
            print(f"    r{row_idx:>3} | " + " | ".join(cells))
        print()

if __name__ == "__main__":
    main()
