"""CLI: labels from xlsx or existing run → draft COA."""
import sys
sys.path.insert(0, ".")
from pathlib import Path
import polars as pl

from openpyxl import load_workbook
from src.fde.ai.coa_drafter import COADrafter
from src.fde.config import load_coa


def extract_from_xlsx(path: Path, sheet: str | int, col: int) -> list[str]:
    wb = load_workbook(path, data_only=True)
    ws = wb.worksheets[sheet] if isinstance(sheet, int) else wb[sheet]
    labels = []
    for row in ws.iter_rows(min_row=1, min_col=col, max_col=col, values_only=True):
        v = row[0]
        if v and str(v).strip():
            labels.append(str(v).strip())
    return labels


def extract_from_run(run_id: str) -> list[str]:
    """Extract unique source labels from quarantine + ledger."""
    labels = set()
    q_path = Path(f"outputs/{run_id}/quarantine.parquet")
    if q_path.exists():
        q = pl.read_parquet(q_path)
        for v in q["source_label"].to_list():
            if v:
                labels.add(str(v).strip())
    return sorted(labels)


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--file", help="Path to xlsx file")
    p.add_argument("--sheet", default=0, help="Sheet name or index")
    p.add_argument("--label-col", type=int, default=1, help="Column number (1-based)")
    p.add_argument("--run", help="Existing run_id (extracts from quarantine)")
    p.add_argument("--coa", required=True, help="Reference COA JSON path")
    p.add_argument("--output", required=True, help="Output draft JSON path")
    args = p.parse_args()

    if not args.file and not args.run:
        print("Need --file or --run")
        sys.exit(1)

    # 1. Extract labels
    if args.file:
        labels = extract_from_xlsx(
            Path(args.file), args.sheet, args.label_col
        )
        source = Path(args.file).name
    else:
        labels = extract_from_run(args.run)
        source = f"run:{args.run}"

    print(f"Extracted {len(labels)} unique labels from {source}")

    if not labels:
        print("No labels found — exiting")
        sys.exit(1)

    # 2. Load reference COA
    coa = load_coa(args.coa)
    print(f"Reference COA: {coa.version} ({len(coa.accounts)} accounts)")

    # 3. Draft
    print("Drafting COA...")
    drafter = COADrafter()
    draft = drafter.draft(labels=labels, existing_coa=coa, source_file=source)

    # 4. Report
    print()
    print("=" * 65)
    print(f"DRAFT COMPLETE")
    print("=" * 65)
    stats = draft.stats
    print(f"  Total    : {stats['total']}")
    print(f"  Resolved : {stats['resolved']}")
    print(f"  Unresolved: {stats['unresolved']}")
    print(f"  Avg conf : {stats['avg_confidence']}")
    print()

    print("Resolved entries:")
    for e in draft.entries:
        if not e.cannot_determine:
            print(f"  [OK] {e.source_label[:40]:<40} -> {e.suggested_code:<8} "
                  f"({e.suggested_name or '?':<25}, {e.confidence:.0%})")

    if stats["unresolved"] > 0:
        print()
        print("Unresolved entries:")
        for e in draft.entries:
            if e.cannot_determine:
                print(f"  [??] {e.source_label[:50]}")

    # 5. Save
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(draft.model_dump_json(indent=2))
    print()
    print(f"Saved: {out}")
    print(f"Status: draft (unreviewed — pipeline won't use until approved)")


if __name__ == "__main__":
    main()
