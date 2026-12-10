"""Re-run the REAL Phase 1-2 datasets with the CURRENT code and compare to the saved baseline ledgers.

    python -m benchmarks.real_regression

Runs in a temporary copy of the repo (your outputs/ are never touched). A run is a regression if its ledger differs from
the baseline or its gate is FAIL. Warnings are listed, not hidden.
"""
from __future__ import annotations
import json, shutil, subprocess, sys, tempfile
from pathlib import Path
import polars as pl

RUNS = {"apple_cf_v1": ["dev/run_cf.py"], "finch_000_bs_v1": ["dev/run_bs.py"], "finch_000_v1": ["dev/run_finch.py"],
        "finch_125_v1": ["dev/run_finch_125.py"],
        "cocacola_pl_v10": ["dev/run_real_validation.py", "data/raw/coca_cola_pnl_long.xlsx", "cocacola_pl_v10"]}


def run(root=".") -> list[dict]:
    root = Path(root).resolve()
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(root, work, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".hypothesis", "demo_out"))
        for rid, cmd in RUNS.items():
            base = root / "outputs" / rid / "ledger.parquet"
            if not base.exists() or not (work / cmd[0]).exists():
                out.append({"run": rid, "status": "skipped (baseline or script missing)"}); continue
            p = subprocess.run([sys.executable, *cmd], cwd=work, capture_output=True, text=True, timeout=300)
            new = work / "outputs" / rid / "ledger.parquet"
            if not new.exists():
                out.append({"run": rid, "status": "CRASH", "detail": (p.stderr or p.stdout)[-200:]}); continue
            key = ["period", "account_code", "amount_minor"]
            b, n = pl.read_parquet(base), pl.read_parquet(new)
            m = json.loads((work / "outputs" / rid / "manifest.json").read_text())
            out.append({"run": rid, "status": "ok", "rows": n.height, "identical": b.select(key).sort(key).equals(n.select(key).sort(key)),
                        "gate": m.get("gate"), "failed_checks": sorted(k for k, v in m["checks_passed"].items() if not v)})
    return out


if __name__ == "__main__":
    for r in run():
        print(r)
