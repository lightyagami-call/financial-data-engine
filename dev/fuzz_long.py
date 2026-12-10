"""Fuzz the LONG-format file (what pipeline actually consumes)."""
import random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import polars as pl
from openpyxl import Workbook


def fuzz(amount, rng):
    if amount is None or rng.random() > 0.20:
        return amount
    choice = rng.choice(["paren", "dollar", "lakh"])
    if choice == "paren" and amount < 0:
        return f"({abs(amount)})"
    if choice == "dollar":
        return f"${amount:,.0f}"
    if choice == "lakh" and amount > 0:
        return f"{amount/1000:.1f}k"
    return amount


def main():
    rng = random.Random(42)
    src = Path("data/raw/coca_cola_pnl_long.xlsx")
    out = Path("data/raw/coca_cola_fuzz_long_v1.xlsx")
    df = pl.read_excel(src)
    print(f"Input: {df.height} rows, cols={df.columns}")
    wb = Workbook()
    ws = wb.active
    ws.title = "P&L_Long"
    ws.append(["Account", "Period", "Amount"])
    n_fuzzed = 0
    for row in df.to_dicts():
        a = row["Amount"]
        na = fuzz(a, rng)
        if na != a:
            n_fuzzed += 1
        p = row["Period"]
        if hasattr(p, "date"):
            p = p.date()
        ws.append([row["Account"], p, na])
    wb.save(out)
    print(f"Fuzzed {n_fuzzed}/{df.height} cells -> {out}")


if __name__ == "__main__":
    main()
