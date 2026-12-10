"""Build ExplainerContext from run artifacts. Pure Python, no LLM."""
import json
from pathlib import Path
import polars as pl

from src.fde.ai.explainer_models import ExplainerContext, ExplainerFact


def _format_number(value_paise: int) -> str:
    """Format paise → $X.XXB or $X.XXM."""
    dollars = value_paise / 100.0
    abs_val = abs(dollars)
    if abs_val >= 1_000_000_000:
        return f"${dollars/1_000_000_000:,.2f}B"
    if abs_val >= 1_000_000:
        return f"${dollars/1_000_000:,.2f}M"
    if abs_val >= 1_000:
        return f"${dollars/1_000:,.2f}K"
    return f"${dollars:,.2f}"


def build_context(
    run_id: str,
    out_dir: Path,
) -> ExplainerContext:
    """Read trace + manifest + factsheet. Build facts dict."""
    facts: dict[str, ExplainerFact] = {}
    stage_names: list[str] = []

    trace_path = out_dir / "trace.jsonl"
    manifest_path = out_dir / "manifest.json"
    factsheet_path = out_dir / "factsheet.json"

    # --- Trace: stages + timing ---
    total_ms = 0.0
    for line in trace_path.read_text().splitlines() if trace_path.exists() else []:
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if evt.get("event") == "stage_end":
            stage = evt["stage"]
            stage_names.append(stage)
            stage_id = f"stage_{stage}"
            elapsed = evt.get("elapsed_ms", 0)
            total_ms += elapsed
            facts[stage_id] = ExplainerFact(
                fact_id=stage_id,
                display_value=f"{elapsed:.0f}ms",
                source="trace",
                category="duration",
            )
            if evt.get("rows_out") is not None:
                facts[f"{stage_id}_rows"] = ExplainerFact(
                    fact_id=f"{stage_id}_rows",
                    display_value=str(evt["rows_out"]),
                    source="trace",
                    category="number",
                )
        elif evt.get("event") == "stage_fail":
            facts[f"stage_{evt['stage']}_failed"] = ExplainerFact(
                fact_id=f"stage_{evt['stage']}_failed",
                display_value="FAILED",
                source="trace",
                category="status",
            )
        elif evt.get("event") == "run_end":
            # Gate status lives in trace run_end (not manifest — contract gap)
            gate_val = evt.get("gate")
            if gate_val and str(gate_val).strip().lower() not in ("", "none", "null"):
                facts["gate_status"] = ExplainerFact(
                    fact_id="gate_status",
                    display_value=str(gate_val),
                    source="trace",
                    category="status",
                )

    facts["total_duration_ms"] = ExplainerFact(
        fact_id="total_duration_ms",
        display_value=f"{total_ms:.0f}ms",
        source="trace",
        category="duration",
    )
    facts["n_stages"] = ExplainerFact(
        fact_id="n_stages",
        display_value=str(len(stage_names)),
        source="trace",
        category="number",
    )

    # --- Manifest: counts + gate ---
    # RULE: never create facts with placeholder values like "unknown"/"?".
    # Those would silently substitute into narrative and mislead readers.
    BAD_VALUES = {"unknown", "?", "none", "null", "n/a", ""}

    def _is_valid(v) -> bool:
        if v is None:
            return False
        return str(v).strip().lower() not in BAD_VALUES

    if manifest_path.exists():
        m = json.loads(manifest_path.read_text())
        # run_id is always known (from filename/param)
        if m.get("run_id"):
            facts["run_id"] = ExplainerFact(fact_id="run_id", display_value=m["run_id"], source="manifest", category="text")
        # gate_status: only if manifest actually has it
        if m.get("gate") and _is_valid(m["gate"]):
            facts["gate_status"] = ExplainerFact(fact_id="gate_status", display_value=m["gate"], source="manifest", category="status")
        # entity: only if valid (factsheet may override later)
        if m.get("entity") and _is_valid(m["entity"]):
            facts["entity"] = ExplainerFact(fact_id="entity", display_value=m["entity"], source="manifest", category="text")
        # period: only if valid
        pr = m.get("period_range")
        if pr and isinstance(pr, list) and pr and _is_valid(pr[0]):
            facts["period"] = ExplainerFact(fact_id="period", display_value=str(pr[0]), source="manifest", category="text")
        # provenance: only if valid
        if m.get("data_provenance") and _is_valid(m["data_provenance"]):
            facts["provenance"] = ExplainerFact(fact_id="provenance", display_value=m["data_provenance"], source="manifest", category="text")
        # counts: str(int) is always valid
        for k, v in (m.get("row_counts") or {}).items():
            if _is_valid(v):
                facts[f"count_{k}"] = ExplainerFact(fact_id=f"count_{k}", display_value=str(v), source="manifest", category="number")

    # --- Factsheet: entity + period + financial numbers ---
    if factsheet_path.exists():
        fs = json.loads(factsheet_path.read_text())
        # Entity: factsheet wins (manifest may have "unknown" placeholder)
        if fs.get("entity") and (
            "entity" not in facts
            or facts["entity"].display_value == "unknown"
        ):
            facts["entity"] = ExplainerFact(
                fact_id="entity",
                display_value=fs["entity"],
                source="factsheet",
                category="text",
            )
        if fs.get("period") and (
            "period" not in facts
            or facts["period"].display_value in ("unknown", "?", "None")
        ):
            facts["period"] = ExplainerFact(
                fact_id="period",
                display_value=str(fs["period"]),
                source="factsheet",
                category="text",
            )
        for code, amt in (fs.get("numbers") or {}).items():
            fact_id = f"val_{code.lower().replace('.', '_')}"
            facts[fact_id] = ExplainerFact(
                fact_id=fact_id,
                display_value=_format_number(amt),
                source="factsheet",
                category="number",
            )
        facts["factsheet_row_count"] = ExplainerFact(
            fact_id="factsheet_row_count",
            display_value=str(fs.get("row_count", 0)),
            source="factsheet",
            category="number",
        )

    # --- Quarantine ---
    q_path = out_dir / "quarantine.parquet"
    if q_path.exists():
        qdf = pl.read_parquet(q_path)
        facts["quarantine_count"] = ExplainerFact(
            fact_id="quarantine_count",
            display_value=str(qdf.height),
            source="quarantine",
            category="number",
        )

    return ExplainerContext(run_id=run_id, facts=facts, stage_names=stage_names)
