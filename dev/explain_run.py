"""CLI: python dev/explain_run.py <run_id>"""
import sys
sys.path.insert(0, ".")
import argparse
from pathlib import Path

from src.fde.ai.process_explainer import ProcessExplainer


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run_id")
    p.add_argument("--out-dir", help="Default: outputs/<run_id>")
    p.add_argument("--output", help="Markdown output path")
    args = p.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else Path(f"outputs/{args.run_id}")
    if not out_dir.exists():
        print(f"Run dir not found: {out_dir}")
        sys.exit(1)

    print(f"Explaining: {args.run_id} (from {out_dir})")
    print()

    explainer = ProcessExplainer()
    result = explainer.explain(args.run_id, out_dir)

    print("=" * 70)
    print(result["narrative_md"])
    print("=" * 70)
    print()
    print(f"Verified  : {result['verified']}")
    print(f"Confidence: {result['confidence']}")
    if result.get("fallback"):
        print("Fallback  : YES (deterministic used)")
    if "llm_cost_usd" in result:
        print(f"LLM cost  : ${result['llm_cost_usd']:.6f}")

    out_path = Path(args.output) if args.output else out_dir / "explanation.md"
    out_path.write_text(result["narrative_md"])
    print(f"Saved     : {out_path}")


if __name__ == "__main__":
    main()
