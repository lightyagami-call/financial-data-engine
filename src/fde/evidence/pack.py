"""Evidence pack — what a reviewer (or hiring manager) can verify without trusting the author.

Every claim in the README should be a row here: run id, input hash, provenance, gate, row accounting, control totals,
failed checks. Provenance is NEVER blended: accuracy statements are scoped to the provenance they were earned on.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from src.fde.contract import CONTRACT_VERSION
from src.fde.core.atomic import atomic_write_text


def collect(runs_root) -> list[dict]:
    rows = []
    for mp in sorted(Path(runs_root).glob("*/manifest.json")):
        m = json.loads(mp.read_text())
        ct = m.get("control_totals", [])
        rows.append({
            "run_id": m["run_id"], "source_type": m["source_type"], "provenance": m["data_provenance"],
            "gate": m.get("gate") or "n/a", "entity": m.get("entity"), "input_hash": m["input_hash"][:12],
            "detail": m["row_counts"].get("detail", 0), "quarantined": m["row_counts"].get("quarantined", 0),
            "control_totals": f"{sum(1 for c in ct if c['passed'])}/{len(ct)}",
            "checks_failed": sorted(k for k, v in m["checks_passed"].items() if not v),
            "contract_version": m.get("contract_version"),
        })
    return rows


def render(rows: list[dict]) -> str:
    gates = Counter(r["gate"] for r in rows); prov = Counter(r["provenance"] for r in rows)
    L = ["# Evidence pack", "",
         f"{len(rows)} runs · contract {CONTRACT_VERSION} · gates: " + ", ".join(f"{k}={v}" for k, v in sorted(gates.items())),
         "", "Provenance breakdown (claims below apply ONLY to the provenance they were earned on): "
         + ", ".join(f"`{k}`={v}" for k, v in sorted(prov.items())), "",
         "| run | source | provenance | gate | rows | quarantined | control totals | failed checks | input |",
         "|---|---|---|---|---:|---:|---|---|---|"]
    for r in rows:
        L.append(f"| {r['run_id']} | {r['source_type']} | {r['provenance']} | {r['gate']} | {r['detail']} | {r['quarantined']} "
                 f"| {r['control_totals']} | {', '.join(r['checks_failed']) or '—'} | `{r['input_hash']}` |")
    L += ["", "## How to read this", "",
          "- `PASS_WITH_WARNINGS` is a real outcome: something was surfaced for a human (sign mix, unmatched total, "
          "identity near-duplicate, duplicate import). It is never rounded up to PASS.",
          "- A number is only quotable together with its provenance label. `synthetic` proves the engine's logic against "
          "known truth; it does not prove behaviour on a client's books.",
          "- Re-run any row: the input hash pins the exact file; the manifest pins engine, CoA and recipe versions."]
    return "\n".join(L) + "\n"


def build_evidence(runs_root, out_md, out_json=None) -> list[dict]:
    rows = collect(runs_root)
    atomic_write_text(out_md, render(rows))
    if out_json:
        atomic_write_text(out_json, json.dumps(rows, indent=2))
    return rows
