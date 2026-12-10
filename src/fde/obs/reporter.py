"""Read trace.jsonl and produce human report."""
import json
from pathlib import Path


def _read_jsonl(path):
    events = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    except Exception:
        pass
    return events


def generate_report(run_id, log_dir=Path("outputs")):
    log_path = Path(log_dir) / run_id / "trace.jsonl"
    events = _read_jsonl(log_path)
    if not events:
        return f"No trace for run '{run_id}'"

    lines = [f"=== TRACE: {run_id} ===", ""]
    rs = next((e for e in events if e["event"] == "run_start"), None)
    re_ = next((e for e in events if e["event"] == "run_end"), None)
    if rs:
        lines.append(f"Started : {rs['ts']}")
    if re_:
        lines.append(f"Duration: {re_['elapsed_ms']/1000:.2f}s")
        lines.append(f"Gate    : {re_.get('gate')}")
    lines.append("")

    lines.append("STAGES:")
    for e in events:
        if e["event"] == "stage_end":
            lines.append(f"  OK  {e['stage']:15s} {e['elapsed_ms']:>8.1f}ms  {e['rows_in']}->{e['rows_out']}")
        elif e["event"] == "stage_fail":
            lines.append(f"  FAIL {e['stage']:15s} {e['elapsed_ms']:>8.1f}ms  row={e.get('current_row')}")
    lines.append("")

    fails = [e for e in events if e["event"] == "stage_fail"]
    if not fails:
        lines.append("No failures")
    else:
        lines.append(f"FAILURES ({len(fails)}):")
        for f in fails:
            exc = f["exception"]
            lines.append("")
            lines.append(f"  STAGE: {exc['stage']}")
            if exc.get("current_row") is not None:
                lines.append(f"  ROW  : {exc['current_row']}")
            lines.append(f"  ERROR: {exc['type']}: {exc['msg']}")
            lines.append("  PATH:")
            for fr in exc["frames"]:
                lines.append(f"    {fr['file']}:{fr['line']} in {fr['func']}()")
                if fr["code"]:
                    lines.append(f"      -> {fr['code']}")
    return "\n".join(lines)
