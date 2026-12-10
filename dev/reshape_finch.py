"""Reshape finch_000 Income Statement — codes as clean strings."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openpyxl import load_workbook, Workbook


SKIP_PROGRAMS = {"TOTAL", "Current Ratio"}


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def clean_code(v):
    """Convert 1103 / 1103.0 / '1103.0' -> '1103'."""
    if v is None:
        return None
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def find_description(row, start=2, end=7):
    for idx in range(start, min(end, len(row))):
        v = row[idx]
        if v is None:
            continue
        s = str(v).strip()
        if not s:
            continue
        if s.replace(".", "").replace("-", "").replace(",", "").isdigit():
            continue
        return s
    return None


def extract(src_path):
    wb = load_workbook(src_path, data_only=True)
    ws = wb["Income Statement"]
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        return []

    header_row = rows[1]
    programs = {}
    for idx in range(7, min(13, len(header_row))):
        if idx < len(header_row) and header_row[idx]:
            name = str(header_row[idx]).strip()
            if any(skip in name for skip in SKIP_PROGRAMS):
                continue
            programs[idx] = name

    data = []
    for r_idx, row in enumerate(rows[3:], start=4):
        if not row or len(row) < 2:
            continue
        code_str = clean_code(row[1])
        if not code_str or ":" in code_str:
            continue
        if not (code_str[0].isdigit() or code_str[0] == "."):
            continue

        desc = find_description(row)
        if not desc:
            continue

        for col_idx, program in programs.items():
            if col_idx >= len(row):
                continue
            amt = row[col_idx]
            if not is_number(amt) or amt == 0:
                continue
            data.append({
                "account_code": code_str,
                "description": desc,
                "program": program,
                "amount": float(amt),
                "source_row": r_idx,
            })
    return data


def write_long(data, out_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "IS_Long"
    ws.append(["Account_Code", "Description", "Program", "Amount", "Source_Row"])
    for d in data:
        ws.append([d["account_code"], d["description"], d["program"],
                   d["amount"], d["source_row"]])
    wb.save(out_path)


if __name__ == "__main__":
    src = Path("data/raw/finch/finch_000.xlsx")
    out = Path("data/raw/finch/finch_000_IS_long.xlsx")
    data = extract(src)
    print(f"Extracted {len(data)} rows")
    print(f"Unique codes (clean): {sorted(set(d['account_code'] for d in data))[:15]}...")
    write_long(data, out)
    print(f"Saved: {out}")
