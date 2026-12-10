"""Inject controlled mess into real file."""
import random, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openpyxl import load_workbook, Workbook


def inject(src_path, out_path, seed=42, rate=0.15):
    rng = random.Random(seed)
    wb_in = load_workbook(src_path, data_only=True)
    ws_in = wb_in.worksheets[0]
    wb_out = Workbook()
    ws_out = wb_out.active
    ws_out.title = ws_in.title
    for row in ws_in.iter_rows(values_only=True):
        new_row = list(row)
        for j, v in enumerate(new_row):
            if not isinstance(v, (int, float)) or rng.random() > rate:
                continue
            choice = rng.choice(["paren", "dollar", "lakh"])
            if choice == "paren" and v < 0:
                new_row[j] = f"({abs(v)})"
            elif choice == "dollar":
                new_row[j] = f"${v:,.0f}"
            elif choice == "lakh" and v > 0:
                new_row[j] = f"{v/1000:.1f}k"
        ws_out.append(new_row)
    wb_out.save(out_path)
    return out_path


if __name__ == "__main__":
    src = Path("data/raw/coca_cola_raw.xlsx")
    out = Path("data/raw/coca_cola_fuzz_v1.xlsx")
    inject(src, out, seed=42)
    print(f"Created: {out}")
