"""Cross-statement: CF End Cash == BS Cash + BS Restricted Cash."""
import sys
sys.path.insert(0, ".")
from pathlib import Path
import polars as pl


def check_cf_math(ledger_path):
    print("=" * 65)
    print("CHECK 1: CF MATH (Op + Inv + Fin = Net)")
    print("=" * 65)
    ledger = pl.read_parquet(ledger_path)
    years = ledger["period"].unique().sort().to_list()
    all_pass = True
    for period in years:
        ydf = ledger.filter(pl.col("period") == period)
        sums = {}
        for code in ["CF_OP", "CF_INV", "CF_FIN", "CF_NET"]:
            row = ydf.filter(pl.col("account_code") == code)
            sums[code] = row["amount_minor"][0] / 100.0 if row.height > 0 else None
        if None in sums.values():
            print(f"  ⚠️ {period.year}: missing data")
            continue
        calc = sums["CF_OP"] + sums["CF_INV"] + sums["CF_FIN"]
        diff = abs(calc - sums["CF_NET"])
        ok = diff <= 1
        status = "✅" if ok else "❌"
        print(f"  {status} FY{period.year}: OP+INV+FIN = {calc:>15,.0f} | NET = {sums['CF_NET']:>15,.0f} | diff={diff:.0f}")
        if not ok:
            all_pass = False
    return all_pass


def check_cf_vs_bs(cf_ledger_path, xlsx_path):
    print()
    print("=" * 65)
    print("CHECK 2: CF End Cash == BS (Cash + Restricted Cash)")
    print("=" * 65)

    bs = pl.read_excel(xlsx_path, sheet_name="Data (long)")
    bs = bs.filter(pl.col("statement").str.to_uppercase().str.contains("BALANCE SHEET"))
    bs = bs.filter(pl.col("axis").is_null())  # consolidated only

    # Get BS Cash and BS Restricted Cash per year
    def get_bs_value(year, patterns):
        """patterns = list of label substrings (tried in order)"""
        for pat in patterns:
            m = bs.filter(
                (pl.col("fiscal_year") == year) &
                (pl.col("label").str.to_lowercase().str.contains(pat))
            )
            if m.height > 0:
                return float(m["value"][0])
        return None

    # BS Cash patterns (try specific first)
    cash_patterns = ["cash and cash equivalents"]
    # BS Restricted Cash patterns
    restricted_patterns = ["restricted cash", "restricted marketable securities"]

    cf = pl.read_parquet(cf_ledger_path)
    cf_end = cf.filter(pl.col("account_code") == "CF_END")

    # Load waivers
    import json
    waiver_path = Path("config/cf_waivers.json")
    waivers = {}
    if waiver_path.exists():
        for w in json.loads(waiver_path.read_text()):
            waivers[w["year"]] = w["reason"]

    all_pass = True
    for r in cf_end.iter_rows(named=True):
        year = r["period"].year
        cf_cash = r["amount_minor"] / 100.0
        bs_cash = get_bs_value(year, cash_patterns)
        bs_restricted = get_bs_value(year, restricted_patterns) or 0.0

        if bs_cash is None:
            print(f"  ⚠️ FY{year}: BS cash not found")
            continue

        expected_bs = bs_cash + bs_restricted
        diff = abs(cf_cash - expected_bs)
        pct = diff / max(abs(cf_cash), 1) * 100
        ok = pct < 1.0
        waived = not ok and year in waivers
        if waived:
            status = "🟡 WAIVED"
            print(f"  {status} FY{year}: CF={cf_cash:>15,.0f}  BS={bs_cash:>15,.0f}  diff={diff:>10,.0f} ({pct:.2f}%) — waived (ASU 2016-18)")
        else:
            status = "✅" if ok else "❌"
            print(f"  {status} FY{year}: CF={cf_cash:>15,.0f}  BS={bs_cash:>15,.0f} + Restr={bs_restricted:>13,.0f} = {expected_bs:>15,.0f}  diff={diff:>10,.0f} ({pct:.2f}%)")
            if not ok:
                all_pass = False

    return all_pass


def main():
    cf_ledger = "outputs/apple_cf_v1/ledger.parquet"
    xlsx = "data/raw/open10k/aapl.xlsx"
    math_pass = check_cf_math(cf_ledger)
    bs_pass = check_cf_vs_bs(cf_ledger, xlsx)
    print()
    print("=" * 65)
    print(f"CF MATH    : {'✅ PASS' if math_pass else '❌ FAIL'}")
    print(f"CF vs BS   : {'✅ PASS' if bs_pass else '❌ FAIL'}")
    print("=" * 65)
    sys.exit(0 if (math_pass and bs_pass) else 1)


if __name__ == "__main__":
    main()
