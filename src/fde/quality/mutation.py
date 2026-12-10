"""Mutation testing — do the tests have teeth?

For each target module: parse AST, create ONE mutant at a time (flip a comparison, swap + and -, flip and/or,
negate a bool constant, bump an int constant), run the module's tests, and record whether the mutant was KILLED
(some test failed) or SURVIVED (all tests still passed = a behaviour no test pins down).

Isolation: each worker mutates its OWN copy of the repo, so parallel mutants cannot contaminate each other.
A fresh PYTHONPYCACHEPREFIX per run prevents stale bytecode from masking a mutant.
Score = killed / (killed + survived). Equivalent mutants cannot be auto-detected; survivors are listed for review.
"""
from __future__ import annotations

import ast
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CMP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt}
BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.FloorDiv}
BOOL = {ast.And: ast.Or, ast.Or: ast.And}
IGNORE_DIRS = {".git", "data", "outputs", "__pycache__", ".pytest_cache", "demo_out", ".venv", "logs", ".hypothesis"}


def _docstring_ids(tree):
    ids = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and n.body:
            f = n.body[0]
            if isinstance(f, ast.Expr) and isinstance(getattr(f, "value", None), ast.Constant) and isinstance(f.value.value, str):
                ids.add(id(f.value))
    return ids


def enumerate_mutants(src: str) -> list[tuple[int, str, int]]:
    """[(node_index, description, lineno)] over a stable ast.walk order."""
    tree = ast.parse(src); doc = _docstring_ids(tree); out = []
    lines = src.splitlines()
    for i, n in enumerate(ast.walk(tree)):
        ln = getattr(n, "lineno", 0)
        if ln and "nomutate" in lines[ln - 1]:        # `# nomutate: <why>` marks a PROVEN-equivalent mutant
            continue
        if isinstance(n, ast.Compare) and len(n.ops) >= 1 and type(n.ops[0]) in CMP:
            out.append((i, f"{type(n.ops[0]).__name__}->{CMP[type(n.ops[0])].__name__}", ln))
        elif isinstance(n, ast.BinOp) and type(n.op) in BIN:
            out.append((i, f"{type(n.op).__name__}->{BIN[type(n.op)].__name__}", ln))
        elif isinstance(n, ast.BoolOp) and type(n.op) in BOOL:
            out.append((i, f"{type(n.op).__name__}->{BOOL[type(n.op)].__name__}", ln))
        elif isinstance(n, ast.Constant) and id(n) not in doc:
            if isinstance(n.value, bool):
                out.append((i, f"{n.value}->{not n.value}", ln))
            elif isinstance(n.value, int):
                out.append((i, f"{n.value}->{n.value + 1}", ln))
    return out


def apply_mutant(src: str, index: int) -> str:
    tree = ast.parse(src)
    for i, n in enumerate(ast.walk(tree)):
        if i != index:
            continue
        if isinstance(n, ast.Compare):
            n.ops[0] = CMP[type(n.ops[0])]()
        elif isinstance(n, ast.BinOp):
            n.op = BIN[type(n.op)]()
        elif isinstance(n, ast.BoolOp):
            n.op = BOOL[type(n.op)]()
        elif isinstance(n, ast.Constant):
            n.value = (not n.value) if isinstance(n.value, bool) else n.value + 1
        break
    return ast.unparse(ast.fix_missing_locations(tree))


def _copy_repo(root: Path, dest: Path):
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(root, dest, ignore=lambda d, names: [n for n in names if n in IGNORE_DIRS or n.endswith(".pyc")])


def _run_tests(workdir: Path, tests: list[str], timeout: int, tag: str) -> bool:
    """True if the test run PASSED."""
    env = {**os.environ, "PYTHONPYCACHEPREFIX": tempfile.mkdtemp(prefix=f"pyc_{tag}_"), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", *tests, "-x", "-q", "--no-header", "-p", "no:cacheprovider",
                            "-p", "no:randomly"], cwd=workdir, env=env, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        return False                                  # a mutant that hangs is detected


def mutate_module(root: Path, module: str, tests: list[str], sample: int, seed: int, timeout: int = 90) -> dict:
    work = Path(tempfile.mkdtemp(prefix="mut_")) / "repo"
    _copy_repo(root, work)
    target = work / module
    original = target.read_text()
    base_ok = _run_tests(work, tests, timeout * 2, "base")
    if not base_ok:
        return {"module": module, "error": "baseline tests fail - cannot mutate", "total": 0}
    muts = enumerate_mutants(original)
    rng = random.Random(seed)
    chosen = muts if len(muts) <= sample else rng.sample(muts, sample)
    chosen.sort(key=lambda m: m[2])
    killed, survivors = 0, []
    t0 = time.time()
    try:
        for idx, desc, ln in chosen:
            target.write_text(apply_mutant(original, idx))
            if not _run_tests(work, tests, timeout, Path(module).stem):
                killed += 1
            else:
                survivors.append({"line": ln, "mutation": desc, "code": original.splitlines()[ln - 1].strip()[:110]})
    finally:
        target.write_text(original)
        shutil.rmtree(work.parent, ignore_errors=True)
    n = len(chosen)
    return {"module": module, "tests": tests, "mutants_available": len(muts), "total": n, "killed": killed,
            "survived": n - killed, "score": round(killed / n, 3) if n else None, "survivors": survivors,
            "seconds": round(time.time() - t0, 1)}


def run_all(root, targets: dict[str, list[str]], sample: int = 15, seed: int = 11, workers: int = 4, out=None) -> dict:
    root = Path(root)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda kv: mutate_module(root, kv[0], kv[1], sample, seed), targets.items()))
    tot = sum(r.get("total", 0) for r in results); kil = sum(r.get("killed", 0) for r in results)
    rep = {"overall_score": round(kil / tot, 3) if tot else None, "mutants": tot, "killed": kil,
           "sample_per_module": sample, "seed": seed, "modules": results}
    if out:
        Path(out).write_text(json.dumps(rep, indent=2))
    return rep


TARGETS = {
    "src/fde/core/money.py": ["tests/foundation", "tests/quality"],
    "src/fde/core/periods.py": ["tests/foundation", "tests/quality"],
    "src/fde/core/signs.py": ["tests/foundation", "tests/quality"],
    "src/fde/core/control_totals.py": ["tests/foundation", "tests/quality"],
    "src/fde/accounting/amounts.py": ["tests/phase3", "tests/foundation", "tests/quality"],
    "src/fde/accounting/journal_checks.py": ["tests/phase3", "tests/quality"],
    "src/fde/accounting/ledger.py": ["tests/phase3", "tests/quality"],
    "src/fde/accounting/statements.py": ["tests/phase3", "tests/quality"],
    "src/fde/saas/mrr.py": ["tests/phase4", "tests/foundation", "tests/quality"],
    "src/fde/saas/identity.py": ["tests/phase4", "tests/foundation", "tests/quality"],
    "src/fde/billing/ar.py": ["tests/phase6", "tests/foundation", "tests/quality"],
    "src/fde/billing/deferred.py": ["tests/phase6", "tests/foundation", "tests/quality"],
    "src/fde/planning/variance.py": ["tests/phase5", "tests/quality"],
}

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("--sample", type=int, default=15); ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="mutation_report.json"); ap.add_argument("--seed", type=int, default=11); ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    t = {k: v for k, v in TARGETS.items() if not a.only or any(o in k for o in a.only)}
    rep = run_all(Path.cwd(), t, a.sample, seed=a.seed, workers=a.workers, out=a.out)
    print(json.dumps({k: rep[k] for k in ("overall_score", "mutants", "killed")}))
    for m in rep["modules"]:
        print(f"{m['module']:<42} {m.get('killed','-')}/{m.get('total','-')}  score={m.get('score')}")
