"""Control totals — verify source's own totals vs computed."""
from dataclasses import dataclass, field
from datetime import date
from typing import Optional
from pathlib import Path
from openpyxl import load_workbook
import json


def load_waivers(path: Path) -> dict:
    """Load documented control total exceptions."""
    if not path.exists():
        return {}
    items = json.loads(path.read_text())
    return {(item["file"], item["identifier"]): item for item in items}


@dataclass
class ControlTotalCheck:
    file: str
    check_name: str
    identifier: str          # row/account/period
    source_total: float
    computed_total: float
    diff: float
    passed: bool


@dataclass
class ControlTotalsResult:
    file: str
    checks: list[ControlTotalCheck] = field(default_factory=list)

    @property
    def passed(self):
        return sum(1 for c in self.checks if c.passed)

    @property
    def failed(self):
        return sum(1 for c in self.checks if not c.passed)

    @property
    def total(self):
        return len(self.checks)

    def pass_rate(self):
        return self.passed / self.total if self.total > 0 else 0.0


def check_finch_000_total_column(path: Path, tolerance_pct=0.001) -> ControlTotalsResult:
    """
    Finch_000 Income Statement: TOTAL column (col 10) must equal
    Low Rent (col 7) + Voucher (col 8) + CFP (col 9).
    """
    wb = load_workbook(path, data_only=True)
    ws = wb["Income Statement"]
    result = ControlTotalsResult(file="finch_000")

    for r in range(5, ws.max_row + 1):
        # Only rows with account code in col 2
        code = ws.cell(row=r, column=2).value
        if code is None:
            continue
        code_str = str(code).strip()
        if not code_str or ":" in code_str:
            continue
        if not (code_str[0].isdigit() or code_str[0] == "."):
            continue

        # Headers at row 2: Low Rent=col8, Voucher=col9, CFP=col10, TOTAL=col11
        low_rent = ws.cell(row=r, column=8).value or 0
        voucher = ws.cell(row=r, column=9).value or 0
        cfp = ws.cell(row=r, column=10).value or 0
        total_col = ws.cell(row=r, column=11).value

        if not all(isinstance(v, (int, float)) for v in (low_rent, voucher, cfp)):
            continue
        if not isinstance(total_col, (int, float)):
            continue

        computed = low_rent + voucher + cfp
        diff = abs(total_col - computed)
        denom = max(abs(total_col), 1.0)
        passed = (diff / denom) <= tolerance_pct

        result.checks.append(ControlTotalCheck(
            file="finch_000",
            check_name="TOTAL = LowRent + Voucher + CFP",
            identifier=f"row {r} code {code_str}",
            source_total=float(total_col),
            computed_total=float(computed),
            diff=diff,
            passed=passed,
        ))
    return result


def check_finch_125_aggregate(path: Path, tolerance_pct=0.001) -> ControlTotalsResult:
    """
    Finch_125: '2021-2023' column (col 21-23) must equal sum of
    2021 (col 6-8) + 2022 (col 11-13) + 2023 (col 16-18).
    """
    wb = load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    result = ControlTotalsResult(file="finch_125")

    creditors = {5: "Multilateral", 6: "IMF", 7: "Bilateral",
                 8: "Commercial", 9: "Bondholders"}
    flows = [("Disbursements", 0), ("Amortization", 1), ("Interest", 2)]
    # Year base columns: 2021 starts at col 6, 2022 at 11, 2023 at 16, aggregate at 21

    for r, creditor in creditors.items():
        for flow_name, flow_offset in flows:
            v2021 = ws.cell(row=r, column=6 + flow_offset).value or 0
            v2022 = ws.cell(row=r, column=11 + flow_offset).value or 0
            v2023 = ws.cell(row=r, column=16 + flow_offset).value or 0
            agg = ws.cell(row=r, column=21 + flow_offset).value

            if not all(isinstance(v, (int, float)) for v in (v2021, v2022, v2023, agg)):
                continue

            computed = v2021 + v2022 + v2023
            diff = abs(agg - computed)
            denom = max(abs(agg), 0.001)
            passed = (diff / denom) <= tolerance_pct

            result.checks.append(ControlTotalCheck(
                file="finch_125",
                check_name="Aggregate = 2021+2022+2023",
                identifier=f"{creditor} {flow_name}",
                source_total=float(agg),
                computed_total=float(computed),
                diff=diff,
                passed=passed,
            ))
    return result


def check_coca_cola_reconciliation(ledger_path: Path, tolerance_pct=0.005) -> ControlTotalsResult:
    """
    Coca-Cola ledger: subtotal formulas per period.
    GP = Rev - COGS, OpInc = GP - SG&A - Other, etc.
    """
    import polars as pl
    df = pl.read_parquet(ledger_path)
    result = ControlTotalsResult(file="coca_cola")

    formulas = [
        ("Gross Profit = Rev - COGS", "5100", [("4000", 1), ("5000", -1)]),
        ("Op Income = GP - SG&A - Other", "6200",
         [("5100", 1), ("6000", -1), ("6100", -1)]),
        ("Consolidated = PreTax - Taxes + DiscOps", "9000",
         [("7400", 1), ("8100", -1), ("9300", 1)]),
        ("Attributable = Consolidated - NCI", "9400",
         [("9000", 1), ("9100", -1)]),
    ]

    periods = df["period"].unique().sort().to_list()
    for period in periods:
        pdf = df.filter(pl.col("period") == period)
        for name, target, comps in formulas:
            tgt_rows = pdf.filter(pl.col("account_code") == target)
            if tgt_rows.height == 0:
                continue
            actual = tgt_rows["amount_minor"][0] / 100.0

            expected = 0.0
            missing = False
            for c_code, mult in comps:
                c_rows = pdf.filter(pl.col("account_code") == c_code)
                if c_rows.height == 0:
                    missing = True
                    break
                expected += (c_rows["amount_minor"][0] / 100.0) * mult
            if missing:
                continue

            diff = abs(actual - expected)
            denom = max(abs(expected), 1.0)
            passed = (diff / denom) <= tolerance_pct

            result.checks.append(ControlTotalCheck(
                file="coca_cola",
                check_name=name,
                identifier=f"{period}",
                source_total=float(actual),
                computed_total=float(expected),
                diff=diff,
                passed=passed,
            ))
    return result


def apply_waivers(result: ControlTotalsResult, waivers: dict) -> ControlTotalsResult:
    """Mark documented exceptions as 'passed' with waiver flag."""
    for check in result.checks:
        key = (check.file, check.identifier)
        if key in waivers and not check.passed:
            check.passed = True
            check.source_total = check.source_total  # preserve
            # Add waiver attribute
            setattr(check, "waived", True)
            setattr(check, "waiver_reason", waivers[key]["reason"])
    return result
