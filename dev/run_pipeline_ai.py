"""One command: AI-augmented pipeline analysis.

Modes:
  python dev/run_pipeline_ai.py --run-id apple_cf_v1              (analyze existing)
  python dev/run_pipeline_ai.py --file x.xlsx --coa config/coa/x.json  (new file)
"""
import sys
sys.path.insert(0, ".")
import argparse
from datetime import date
from pathlib import Path

from src.fde.ai.diagnostician import Diagnostician
from src.fde.ai.guardian import Guardian, CheckStatus
from src.fde.ai.process_explainer import ProcessExplainer
from src.fde.ai.triage_agent import TriageAgent
from src.fde.config import load_coa
from src.fde.pipeline.run import run_pipeline, PipelineConfig


def header(text):
    print()
    print("=" * 70)
    print(f" {text}")
    print("=" * 70)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--run-id")
    p.add_argument("--file")
    p.add_argument("--coa")
    p.add_argument("--entity", default="UNKNOWN_ENTITY")
    p.add_argument("--period", default="2024-12-31")
    p.add_argument("--debate", action="store_true",
                   help="Enable multi-agent debate on Diagnostician failures")
    args = p.parse_args()

    if not args.file and not args.run_id:
        print("Need --file or --run-id")
        sys.exit(1)

    # MODE 1: analyze existing run
    if args.run_id and not args.file:
        run_id = args.run_id
        out_dir = Path(f"outputs/{run_id}")
        if not out_dir.exists():
            print(f"Run not found: {out_dir}")
            sys.exit(1)

        header(f"AI ANALYSIS: {run_id}")

        print("\n[1/2] Process Explainer")
        try:
            exp = ProcessExplainer().explain(run_id, out_dir)
            print(exp["narrative_md"][:600])
            print(f"\n  Confidence: {exp['confidence']}")
            print(f"  Refused   : {exp.get('refused', False)}")
        except Exception as e:
            print(f"  Failed: {e}")

        print("\n[2/2] Factsheet summary")
        fs_path = out_dir / "factsheet.json"
        if fs_path.exists():
            import json
            fs = json.loads(fs_path.read_text())
            print(f"  scope: {fs.get('scope', 'legacy')}")
            print(f"  row_count: {fs.get('row_count')}")
            print(f"  entity: {fs.get('entity')}")

        print()
        return

    # MODE 2: process new file
    if not args.coa:
        print("--coa required with --file")
        sys.exit(1)

    file_path = Path(args.file)
    run_id = args.run_id or f"ai_{file_path.stem}_{date.today().isoformat()}"
    out_dir = Path(f"outputs/{run_id}")
    out_dir.mkdir(parents=True, exist_ok=True)

    coa = load_coa(args.coa)
    config = PipelineConfig(
        label_column="Account", amount_column="Amount",
        entity=args.entity, period=date.fromisoformat(args.period),
        measure_type="flow", data_provenance="real_anonymized",
    )

    header(f"AI PIPELINE: {file_path.name}")
    print(f"Run  : {run_id}")
    print(f"COA  : {coa.version}")
    print(f"Out  : {out_dir}")

    print("\n[1/5] Engine pipeline")
    result = run_pipeline(
        file_path=file_path, run_id=run_id, config=config,
        coa=coa.to_entries(), out_dir=out_dir, approval_date=date.today(),
    )
    print(f"  Gate       : {result.gate.value}")
    print(f"  Rows       : {result.ledger_df.height}")
    print(f"  Quarantined: {result.quarantine_count}")

    print("\n[2/5] Guardian")
    verdict = Guardian().validate(out_dir / "ledger.parquet", run_id, "pnl")
    print(f"  Verdict: {verdict.verdict.value}")

    print("\n[3/5] Triage")
    if result.quarantine_count > 0:
        try:
            report = TriageAgent().triage(
                run_id=run_id,
                quarantine_path=out_dir / "quarantine.parquet",
                coa=coa,
            )
            print(f"  Total: {report.stats['total']}")
            print(f"  By type: {report.stats['by_type']}")
            (out_dir / "triage.json").write_text(report.model_dump_json(indent=2))
        except Exception as e:
            print(f"  Failed: {e}")
    else:
        print("  No quarantine — skipped")

    print("\n[4/5] Diagnostician")
    if verdict.verdict == CheckStatus.FAIL:
        try:
            diag = Diagnostician().diagnose(verdict)
            if diag.diagnosis:
                print(f"  Root cause: {diag.diagnosis.root_cause[:80]}")
                print(f"  Confidence: {diag.diagnosis.confidence:.0%}")
                print(f"  Cost      : ${diag.total_cost_usd:.6f}")
            elif diag.failure:
                print(f"  Diagnosis failure: {diag.failure.reason}")

            # Multi-agent debate (opt-in via --debate)
            if args.debate:
                try:
                    from src.fde.ai.debate import DebateAgent
                    from src.fde.ai.debate_models import DebateBudget
                    print(f"  Running debate...")
                    debate_agent = DebateAgent(budget=DebateBudget())
                    debate_result = debate_agent.debate(verdict, diag)
                    print(f"    {debate_result.summary()}")
                    (out_dir / "debate.json").write_text(debate_result.model_dump_json(indent=2))
                except Exception as de:
                    print(f"    Debate failed: {de}")

            (out_dir / "diagnosis.json").write_text(diag.model_dump_json(indent=2))
        except Exception as e:
            print(f"  Failed: {e}")
    else:
        print("  Guardian PASS — skipped")

    print("\n[5/5] Process Explainer")
    try:
        exp = ProcessExplainer().explain(run_id, out_dir)
        if exp.get("refused"):
            print(f"  REFUSED: {exp['refusal_reason'][:80]}")
        else:
            print(f"  Generated: {len(exp['narrative_md'])} chars")
            print(f"  Confidence: {exp['confidence']}")
        (out_dir / "explanation.md").write_text(exp["narrative_md"])
    except Exception as e:
        print(f"  Failed: {e}")

    # Cross-check observer (silent, informational)
    source_files = list(file_path.parent.glob(f"*{file_path.stem}*"))
    if source_files:
        print("\n[6/6] Cross-check (independent parse vs ledger)")
        try:
            from src.fde.ai.cross_check import cross_check
            cc = cross_check(
                ledger_path=out_dir / "ledger.parquet",
                source_xlsx=source_files[0],
                run_id=run_id,
                amount_col_idx=1,
            )
            print(f"  {cc.summary()}")
            if cc.disagreement_count > 0:
                print(f"  Warnings (not failures):")
                for d in cc.disagreements[:3]:
                    print(f"    row {d.source_row}: {d.reason}")
        except Exception as e:
            print(f"  Cross-check skipped: {e}")
    else:
        print("\n[6/6] Cross-check: source file not found, skipped")

    header("DONE")
    print(f"Run    : {run_id}")
    print(f"Output : {out_dir}")
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            print(f"  {f.name} ({f.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
