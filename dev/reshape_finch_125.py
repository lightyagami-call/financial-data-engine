"""Reshape finch_125 debt flows to long format."""
from datetime import date
from pathlib import Path
from openpyxl import load_workbook, Workbook


CREDITORS = {
    5: ("MULTILATERAL", "Multilateral"),
    6: ("IMF", "IMF"),
    7: ("BILATERAL", "Bilateral"),
    8: ("COMMERCIAL", "Commercial bank and other"),
    9: ("BONDHOLDERS", "Bondholders"),
}

# Excel column positions per year × flow
YEARS = {
    2021: {"DISB": 6, "AMORT": 7, "INT": 8},
    2022: {"DISB": 11, "AMORT": 12, "INT": 13},
    2023: {"DISB": 16, "AMORT": 17, "INT": 18},
}

SCALE = 1_000_000_000  # US$ billion -> raw USD


def extract(src_path):
    wb = load_workbook(src_path, data_only=True)
    ws = wb.worksheets[0]

    rows = []
    for r_idx, (cred_code, cred_name) in CREDITORS.items():
        for year, cols in YEARS.items():
            for flow, col in cols.items():
                amt = ws.cell(row=r_idx, column=col).value
                if amt is None or not isinstance(amt, (int, float)):
                    continue
                code = f"{cred_code}_{flow}"
                rows.append({
                    "account_code": code,
                    "creditor": cred_name,
                    "period": date(year, 12, 31),
                    "flow": flow,
                    "amount": float(amt) * SCALE,
                    "source_row": r_idx,
                })
    return rows


def write_long(data, out_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Debt_Long"
    ws.append(["Account_Code", "Creditor", "Period", "Flow", "Amount", "Source_Row"])
    for d in data:
        ws.append([d["account_code"], d["creditor"], d["period"],
                   d["flow"], d["amount"], d["source_row"]])
    wb.save(out_path)


if __name__ == "__main__":
    src = Path("data/raw/finch/finch_125.xlsx")
    out = Path("data/raw/finch/finch_125_long.xlsx")
    data = extract(src)
    print(f"Extracted {len(data)} rows")
    print(f"Unique codes: {len(set(d['account_code'] for d in data))}")
    print(f"Sample codes: {sorted(set(d['account_code'] for d in data))[:8]}")
    write_long(data, out)
    print(f"Saved: {out}")
