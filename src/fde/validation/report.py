from pathlib import Path
from src.fde.validation.triage import summary_by_category


def render_real_report(score, out_path):
    lines = []
    add = lines.append
    add(f"# Real-File Validation Report")
    add(f"**Run:** `{score.run_id}`  ")
    add(f"**Input:** `{score.input_file}`  ")
    add(f"**Provenance:** `{score.data_provenance}`  ")
    add("")
    add(f"## Engine-side")
    add(f"- Ledger rows: {score.ledger_rows}")
    add(f"- Quarantined: {score.quarantine_rows}")
    add(f"- Cell fixes: {score.cell_fixes}")
    add(f"- Gate: `{score.gate_before_human}`")
    add("")
    add(f"## Golden sample")
    add(f"- Verified: {score.sample_verified}")
    add(f"- Match: {score.sample_match}")
    add(f"- Mismatch: {score.sample_mismatch}")
    add(f"- Accuracy: {score.accuracy_on_verified:.2%}")
    add("")
    add(f"## Failures")
    if not score.failures:
        add("_No failures._")
    else:
        for cat, cnt in summary_by_category(score.failures).items():
            add(f"- {cat}: {cnt}")
    add("")
    passed = score.is_pass()
    add(f"**Result:** {'✅ PASS' if passed else '❌ FAIL'}")
    add("")
    add("_Hand-checked only. No synthetic numbers._")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines))
    return out_path
