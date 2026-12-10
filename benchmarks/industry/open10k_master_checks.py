"""Extract Open10K Master Checks — detect header by FY columns."""
import json
from pathlib import Path
from openpyxl import load_workbook


def extract_master_checks(xlsx_path: Path) -> list[dict]:
    wb = load_workbook(xlsx_path, data_only=True)
    ws = wb["Master Checks"]

    # Find header row: where >=5 columns start with "FY"
    header_row = None
    year_cols = {}
    for r in range(1, 15):
        temp_years = {}
        for c in range(2, min(20, ws.max_column + 1)):
            v = ws.cell(row=r, column=c).value
            if v and str(v).strip().upper().startswith("FY"):
                try:
                    year_num = int(str(v).replace("FY", "").strip())
                    temp_years[c] = year_num
                except ValueError:
                    pass
        if len(temp_years) >= 5:
            header_row = r
            year_cols = temp_years
            break

    if header_row is None:
        print("No header row found (need >=5 FY columns)")
        return []

    print(f"Header at row {header_row}, {len(year_cols)} FY columns: "
          f"{sorted(year_cols.values())}")

    # Extract checks: any row below header with numeric data in year columns
    checks = []
    for r in range(header_row + 1, ws.max_row + 1):
        check_name = ws.cell(row=r, column=1).value
        if not check_name or not str(check_name).strip():
            continue

        years_data = {}
        for c, year in year_cols.items():
            v = ws.cell(row=r, column=c).value
            if isinstance(v, (int, float)):
                years_data[year] = float(v)

        # Must have real data (not just section header)
        if len(years_data) >= 3:
            checks.append({
                "check_name": str(check_name).strip(),
                "years": years_data,
                "all_pass": all(abs(v) < 1 for v in years_data.values()),
            })

    return checks


def to_golden_cases(checks: list[dict]) -> list[dict]:
    golden = []
    for i, check in enumerate(checks):
        golden.append({
            "id": f"open10k_apple_{i+1:02d}",
            "source": "open10k_master_checks",
            "check_name": check["check_name"],
            "expected": {
                "per_year": check["years"],
                "all_pass": check["all_pass"],
            },
            "test_criteria": {
                "guardian_must_match": True,
                "diagnostician_must_flag_if_fail": True,
            },
        })
    return golden


if __name__ == "__main__":
    xlsx = Path("data/raw/open10k/aapl.xlsx")
    if not xlsx.exists():
        raise SystemExit(f"File not found: {xlsx}")

    checks = extract_master_checks(xlsx)
    print(f"\nExtracted {len(checks)} checks\n")

    for c in checks:
        status = "PASS" if c["all_pass"] else "FAIL"
        print(f"  [{status}] {c['check_name'][:70]}")
        if not c["all_pass"]:
            fails = {y: v for y, v in c["years"].items() if abs(v) >= 1}
            print(f"         non-zero: {fails}")

    golden = to_golden_cases(checks)
    out = Path("benchmarks/industry/open10k_apple_checks.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(golden, indent=2))
    print(f"\nSaved {len(golden)} golden cases -> {out}")
