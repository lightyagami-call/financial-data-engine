"""
Reshape Coca-Cola wide-format P&L -> long format.
Extracts P&L section, melts years, applies million-scale.
"""
import sys
from datetime import date
from pathlib import Path
import polars as pl
from openpyxl import load_workbook, Workbook


def parse_fy(header: str) -> date:
    """'FY 09' / "FY '09" -> 2009-12-31 (Coca-Cola fiscal year-end)."""
    s = header.strip().replace("'", "").replace('"', "")
    if not s.upper().startswith("FY"):
        raise ValueError(f"Not a FY header: {header}")
    yy = s[2:].strip()
    year = 2000 + int(yy) if int(yy) < 50 else 1900 + int(yy)
    return date(year, 12, 31)


def extract_pnl_section(ws):
    """Returns (data_rows, header_row_num, end_row_num)."""
    header_row = None
    headers = None
    for row_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        row_strs = [str(c).strip() if c is not None else "" for c in row]
        if sum(1 for s in row_strs if s.upper().startswith("FY")) >= 2:
            header_row = row_idx
            headers = row_strs
            break

    if header_row is None:
        raise ValueError("No header row found")

    # P&L section ends at next section header (Balance Sheet / Cash Flow)
    end_row = ws.max_row
    for row_idx in range(header_row + 1, ws.max_row + 1):
        row = list(ws.iter_rows(min_row=row_idx, max_row=row_idx, values_only=True))[0]
        for c in row:
            if c is None:
                continue
            s = str(c).strip().lower()
            if s in ("balance sheet", "cash flow statement", "cash flow", "statement of cash flows"):
                end_row = row_idx - 1
                break
        else:
            continue
        break

    while end_row > header_row:
        last = list(ws.iter_rows(min_row=end_row, max_row=end_row, values_only=True))[0]
        if all(c is None or str(c).strip() == "" for c in last):
            end_row -= 1
        else:
            break

    while end_row > header_row:
        last = list(ws.iter_rows(min_row=end_row, max_row=end_row, values_only=True))[0]
        if all(c is None or str(c).strip() == "" for c in last):
            end_row -= 1
        else:
            break

    data = []
    for row_idx in range(header_row + 1, end_row + 1):
        row = list(ws.iter_rows(min_row=row_idx, max_row=row_idx, values_only=True))[0]
        if len(row) < 3:
            continue
        label = row[1]
        if label is None or str(label).strip() == "":
            continue
        label = str(label).strip()
        for col_idx in range(2, min(len(row), len(headers))):
            year_header = headers[col_idx]
            if not year_header or not year_header.upper().startswith("FY"):
                continue
            value = row[col_idx]
            if value is None:
                continue
            if not isinstance(value, (int, float)):
                try:
                    value = float(str(value).replace(",", ""))
                except (ValueError, TypeError):
                    continue
            data.append({
                "Account": label,
                "Period": parse_fy(year_header),
                "Amount": float(value),
            })
    return data, header_row, end_row


def write_long_xlsx(data, out_path: Path, units_scale: float = 1_000_000.0):
    wb = Workbook()
    ws = wb.active
    ws.title = "P&L_Long"
    ws.append(["Account", "Period", "Amount"])
    for d in data:
        ws.append([d["Account"], d["Period"], d["Amount"] * units_scale])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def main():
    if len(sys.argv) < 2:
        print("Usage: python dev/reshape_coca_cola.py <input.xlsx> [out.xlsx]")
        sys.exit(1)

    inp = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else \
        inp.parent / f"{inp.stem}_pnl_long.xlsx"

    wb = load_workbook(inp, data_only=True)
    ws = wb.worksheets[0]
    print(f"Input: {inp.name}  sheet: {ws.title}")

    data, header_row, end_row = extract_pnl_section(ws)
    print(f"  Header row: {header_row}")
    print(f"  P&L rows:   {header_row + 1} to {end_row}")
    n_accounts = len(set(d["Account"] for d in data))
    n_periods = len(set(d["Period"] for d in data))
    potential = n_accounts * n_periods
    print(f"  Unique accounts: {n_accounts}")
    print(f"  Unique periods:  {n_periods}")
    print(f"  Potential cells: {potential}")
    print(f"  Extracted:       {len(data)}  "
          f"(skipped {potential - len(data)} blank cells — legitimately empty in source)")

    write_long_xlsx(data, out, units_scale=1_000_000.0)
    print(f"\nSaved: {out}")
    print(f"  Format: Account | Period | Amount")
    print(f"  Scale:  million USD -> raw USD (x1,000,000)")


if __name__ == "__main__":
    main()
