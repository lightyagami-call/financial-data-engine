"""Reshape BS → long. Section-aware, skip totals AND ratios, diagnostics."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openpyxl import load_workbook, Workbook


SECTION_KEYWORDS = {
    "assets": "asset",
    "liabilities": "liability",
    "liabilities and equity": "liability",
    "equity": "equity",
    "net assets": "equity",
    "fund balance": "equity",
    "members equity": "equity",
    "partners capital": "equity",
}

# Columns that are METRICS, not dollar programs — skip entirely
SKIP_PROGRAM_KEYWORDS = ["TOTAL", "CURRENT RATIO", "RATIO", "PERCENT", "%", "NUMBER OF", "MONTHS"]


def detect_section(row):
    for idx in range(2, min(6, len(row))):
        v = row[idx] if idx < len(row) else None
        if v is None:
            continue
        s = str(v).strip().rstrip(":").strip().lower()
        if s in SECTION_KEYWORDS:
            return SECTION_KEYWORDS[s]
    return None


def is_total_row(desc):
    if not desc:
        return False
    d = str(desc).strip().lower()
    if d.startswith("total"):
        return True
    if d == "total":
        return True
    if " total " in f" {d} ":
        return True
    return False


def clean_code(v):
    if v is None:
        return None
    s = str(v).strip()
    if s.endswith(".0") and len(s) > 2:
        s = s[:-2]
    return s


def extract(src_path):
    wb = load_workbook(src_path, data_only=True)
    ws = wb["Balance Sheet"]
    rows = list(ws.iter_rows(values_only=True))

    if len(rows) < 3:
        return [], {}, {}, {}, {}

    header = rows[1]
    programs = {}
    skipped_cols = {}
    for idx in range(7, min(15, len(header))):
        if idx < len(header) and header[idx]:
            name = str(header[idx]).strip()
            name_upper = name.upper()
            if any(kw in name_upper for kw in SKIP_PROGRAM_KEYWORDS):
                skipped_cols[idx] = name
                continue
            programs[idx] = name

    # Diagnostics
    diag = {
        "rows_scanned": len(rows) - 3,
        "no_code": 0,
        "code_not_numeric": 0,
        "no_description": 0,
        "is_total": 0,
        "no_section": 0,
        "all_zero": 0,
        "captured_rows": 0,
    }

    data = []
    current_section = None
    section_row_counts = {"asset": 0, "liability": 0, "equity": 0}
    section_transitions = []

    for r_idx, row in enumerate(rows[3:], start=4):
        if not row:
            continue

        section = detect_section(row)
        if section:
            if section != current_section:
                section_transitions.append(f"r{r_idx}: → {section}")
            current_section = section

        code_str = clean_code(row[1] if len(row) > 1 else None)
        if not code_str:
            diag["no_code"] += 1
            continue
        if ":" in code_str or not (code_str[0].isdigit() or code_str[0] == "."):
            diag["code_not_numeric"] += 1
            continue

        desc = None
        # Search multiple columns - totals often have labels in cols 2-4
        for desc_idx in (5, 4, 6, 3, 2):
            if desc_idx < len(row) and row[desc_idx]:
                v = row[desc_idx]
                if isinstance(v, str) and v.strip():
                    desc = v.strip()
                    break
        if not desc:
            diag["no_description"] += 1
            continue

        if is_total_row(desc):
            diag["is_total"] += 1
            continue

        if current_section is None:
            diag["no_section"] += 1
            continue

        had_amount = False
        for col_idx, program in programs.items():
            if col_idx >= len(row):
                continue
            amt = row[col_idx]
            if not isinstance(amt, (int, float)) or amt == 0:
                continue
            data.append({
                "account_code": code_str,
                "description": desc,
                "section": current_section,
                "program": program,
                "amount": float(amt),
                "source_row": r_idx,
            })
            had_amount = True

        if had_amount:
            diag["captured_rows"] += 1
            section_row_counts[current_section] = section_row_counts.get(current_section, 0) + 1
        else:
            diag["all_zero"] += 1

    return data, programs, section_row_counts, section_transitions, diag, skipped_cols


def write_long(data, out_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "BS_Long"
    ws.append(["Account_Code", "Description", "Section", "Program", "Amount", "Source_Row"])
    for d in data:
        ws.append([d["account_code"], d["description"], d["section"],
                   d["program"], d["amount"], d["source_row"]])
    wb.save(out_path)


if __name__ == "__main__":
    src = Path("data/raw/finch/finch_000.xlsx")
    out = Path("data/raw/finch/finch_000_bs_long.xlsx")
    data, programs, section_rows, transitions, diag, skipped_cols = extract(src)

    print("=" * 60)
    print("BS RESHAPE v2")
    print("=" * 60)
    print(f"Programs      : {programs}")
    print(f"Skipped cols  : {skipped_cols}")
    print(f"Transitions   : {transitions}")
    print()
    print(f"DIAGNOSTICS:")
    for k, v in diag.items():
        print(f"  {k:<20} {v}")
    print()
    print(f"Section rows  : {section_rows}")
    print(f"Extracted     : {len(data)} detail rows")
    print(f"Unique codes  : {len(set(d['account_code'] for d in data))}")
    print()
    print("Section sums:")
    for sec in ("asset", "liability", "equity"):
        cnt = sum(1 for d in data if d["section"] == sec)
        total = sum(d["amount"] for d in data if d["section"] == sec)
        print(f"  {sec:<10} {cnt:>3} rows  sum={total:>15,.0f}")

    # A = L + E check
    asset_sum = sum(d["amount"] for d in data if d["section"] == "asset")
    liab_sum = sum(d["amount"] for d in data if d["section"] == "liability")
    eq_sum = sum(d["amount"] for d in data if d["section"] == "equity")
    diff = asset_sum - (liab_sum + eq_sum)
    pct = abs(diff) / max(abs(asset_sum), 1) * 100
    print()
    print("A = L + E CHECK (global):")
    print(f"  Assets      = {asset_sum:>15,.0f}")
    print(f"  Liabilities = {liab_sum:>15,.0f}")
    print(f"  Equity      = {eq_sum:>15,.0f}")
    print(f"  L + E       = {liab_sum + eq_sum:>15,.0f}")
    print(f"  Diff        = {diff:>15,.0f}  ({pct:.2f}% off)")

    write_long(data, out)
    print(f"\nSaved: {out}")
