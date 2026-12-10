"""CLI: python dev/trace.py <run_id>"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.fde.obs.reporter import generate_report

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python dev/trace.py <run_id>")
        sys.exit(1)
    print(generate_report(sys.argv[1]))
