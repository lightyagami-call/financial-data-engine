"""Registry CLI — list, verify, show, clear."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.fde.registry import Registry


def cmd_list():
    r = Registry()
    s = r.stats()
    print("=" * 60)
    print(f"MASTER REGISTRY — {s['sources']} sources, {s['coa_versions']} COA, {s['runs']} runs")
    print("=" * 60)
    print("\nSOURCES:")
    for row in r.list_sources():
        print(f"  {row[0]}  {row[1]:<35}  {row[3]}")
    print("\nCOA VERSIONS:")
    for row in r.list_coa_versions():
        print(f"  v{row[0]:<8}  acc={row[2]:>2}  rules={row[3]:>2}")
    print("\nRUNS:")
    for row in r.list_runs():
        print(f"  {row[0]:<28}  v{row[2]}  {row[3]:<6}  rows={row[4]:>3}  q={row[5]}")
    r.close()


def cmd_verify():
    r = Registry()
    v = r.verify()
    print(f"Verify: {'PASS' if v['valid'] else 'FAIL'}")
    print(f"  Counts: {v['counts']}")
    if v["issues"]:
        for i in v["issues"]:
            print(f"  - {i}")
    if v["orphan_sources"]:
        print(f"  Orphan sources: {v['orphan_sources']}")
    if v["orphan_coas"]:
        print(f"  Orphan COAs: {v['orphan_coas']}")
    r.close()


def cmd_show(run_id):
    r = Registry()
    runs = [x for x in r.list_runs() if x[0] == run_id]
    if not runs:
        print(f"Not found: {run_id}")
        return
    run = runs[0]
    src = r.source_for_run(run_id)
    print(f"Run    : {run[0]}")
    print(f"COA    : v{run[2]}")
    print(f"Gate   : {run[3]}")
    print(f"Rows   : {run[4]}  Quarantine: {run[5]}")
    print(f"Source : {src[1] if src else 'MISSING'}")
    r.close()


def cmd_clear(target):
    if target == "all":
        if input("Clear ENTIRE registry? yes: ") != "yes":
            print("Cancelled")
            return
    r = Registry()
    r.clear(target)
    print(f"Cleared: {target}")
    r.close()


def main():
    if len(sys.argv) < 2:
        print("Usage: registry_cli.py <list|verify|show ID|clear TARGET>")
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "list":
        cmd_list()
    elif cmd == "verify":
        cmd_verify()
    elif cmd == "show" and len(sys.argv) > 2:
        cmd_show(sys.argv[2])
    elif cmd == "clear" and len(sys.argv) > 2:
        cmd_clear(sys.argv[2])
    else:
        print(f"Unknown: {cmd}")


if __name__ == "__main__":
    main()
