#!/usr/bin/env bash
# One-command demo of the blind table engine on the bundled synthetic sample (seed 42, ~3.4k dirty rows, 10 tables).
# The engine sees ONLY raw_* files + fx_rates. Answer keys are used afterwards, by the scorer, to grade the result.
set -euo pipefail
cd "$(dirname "$0")/.."
SRC=corpus/finance_factory_tune_tiny
RAW=$(mktemp -d); OUT=${1:-demo_out}
cp "$SRC"/raw_*.csv "$SRC"/fx_rates*.csv "$RAW"/
rm -rf "$OUT"
echo "== 1. blind export (no answer keys) =="
python3 -m src.fde.tables.export "$RAW" "$OUT" > /dev/null
python3 - "$OUT" <<'PY'
import json, sys
m = json.load(open(f"{sys.argv[1]}/manifest.json"))
print("answer_keys_used:", m["answer_keys_used"])
print(f"{'table':<16}{'rows':>6}{'accepted':>9}{'repaired':>9}{'quarant.':>9}{'review':>7}{'posted':>7}")
for t, s in m["tables"].items():
    print(f"{t:<16}{s['total_rows']:>6}{s['accepted']:>9}{s['repaired']:>9}{s['quarantined']:>9}{s['audit_review']:>7}{s['posted']:>7}")
print("cross-table ties:", m["ties_summary"])
PY
echo; echo "== 2. grade against hidden answers (benchmark only) =="
python3 -m benchmarks.factory_audit_score "$OUT" "$SRC"
echo; echo "Outputs in $OUT/: posted/ review/ quarantined/ repairs/ ties_report.json manifest.json"
