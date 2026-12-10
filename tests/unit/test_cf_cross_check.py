"""Tests for CF Math and CF vs BS Cross-statement checks."""
import polars as pl
import pytest
from pathlib import Path

def test_cf_math_equation():
    """CF Math: Op + Inv + Fin = Net Change."""
    ledger_path = Path("outputs/apple_cf_v1/ledger.parquet")
    if not ledger_path.exists():
        pytest.skip("Apple CF ledger not found")
        
    ledger = pl.read_parquet(ledger_path)
    years = ledger["period"].unique().to_list()
    
    for period in years:
        ydf = ledger.filter(pl.col("period") == period)
        sums = {}
        for code in ["CF_OP", "CF_INV", "CF_FIN", "CF_NET"]:
            row = ydf.filter(pl.col("account_code") == code)
            sums[code] = row["amount_minor"][0] / 100.0 if row.height > 0 else 0
            
        calc_net = sums["CF_OP"] + sums["CF_INV"] + sums["CF_FIN"]
        # Tolerance $1
        assert abs(calc_net - sums["CF_NET"]) <= 1, f"CF Math failed for FY{period.year}"

def test_cf_vs_bs_cash():
    """CF End Cash should match BS Cash (or documented waiver)."""
    # Waivers are known accounting changes (ASU 2016-18)
    waivers = {2019, 2020, 2021, 2022, 2023}
    
    cf_ledger_path = Path("outputs/apple_cf_v1/ledger.parquet")
    xlsx_path = Path("data/raw/open10k/aapl.xlsx")
    
    if not cf_ledger_path.exists() or not xlsx_path.exists():
        pytest.skip("Apple data not found")
        
    cf = pl.read_parquet(cf_ledger_path)
    bs = pl.read_excel(xlsx_path, sheet_name="Data (long)")
    bs = bs.filter(pl.col("statement").str.to_uppercase().str.contains("BALANCE SHEET")).filter(pl.col("axis").is_null())
    
    cf_end = cf.filter(pl.col("account_code") == "CF_END")
    
    for r in cf_end.iter_rows(named=True):
        year = r["period"].year
        cf_cash = r["amount_minor"] / 100.0
        
        # Get BS Cash
        bs_cash_match = bs.filter((pl.col("fiscal_year") == year) & (pl.col("label").str.to_lowercase() == "cash and cash equivalents"))
        if bs_cash_match.height == 0:
            continue
            
        bs_cash = float(bs_cash_match["value"][0])
        diff = abs(cf_cash - bs_cash)
        pct = diff / max(abs(cf_cash), 1) * 100
        
        if year in waivers:
            assert pct < 6.0, f"FY{year} waiver threshold exceeded (diff: {pct:.2f}%)"
        else:
            assert pct < 1.0, f"FY{year} mismatch (CF: {cf_cash}, BS: {bs_cash})"
