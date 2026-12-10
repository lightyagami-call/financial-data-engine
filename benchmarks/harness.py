"""Benchmark harness — simplified. Uses pytest exit code + summary counts."""
import hashlib
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from pathlib import Path


BASELINE_PATH = Path("benchmarks/baseline.json")


@dataclass
class BenchmarkSnapshot:
    test_passed: int
    test_failed: int
    golden_hashes: dict
    config_hash: str
    captured_at: str

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def _run_pytest():
    """Run pytest -q, parse summary line only. Simple + reliable."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-q", "--tb=no", "--no-header", "-p", "no:cacheprovider"],
        capture_output=True, text=True,
    )
    passed = 0
    failed = 0
    # Summary: "234 passed" or "234 passed, 2 failed" or "232 passed, 2 failed, 3 skipped"
    m_p = re.search(r"(\d+)\s+passed", result.stdout)
    m_f = re.search(r"(\d+)\s+failed", result.stdout)
    if m_p:
        passed = int(m_p.group(1))
    if m_f:
        failed = int(m_f.group(1))

    if passed == 0 and failed == 0:
        print("WARN: no tests parsed")
        print("Last 10 lines of output:")
        for line in result.stdout.splitlines()[-10:]:
            print(f"  {line}")

    return passed, failed


def _hash_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _hash_outputs():
    hashes = {}
    for d in Path("outputs").rglob("*"):
        if d.is_file() and d.suffix in (".parquet", ".json") and "trace" not in d.name:
            key = str(d.relative_to("outputs"))
            hashes[key] = _hash_file(d)
    return hashes


def _hash_config():
    h = hashlib.sha256()
    for path in sorted(Path("config").rglob("*.json")):
        h.update(path.read_bytes())
    return h.hexdigest()[:16]


def capture_baseline():
    print("Capturing baseline...")
    passed, failed = _run_pytest()
    golden = _hash_outputs()
    config = _hash_config()
    return BenchmarkSnapshot(
        test_passed=passed,
        test_failed=failed,
        golden_hashes=golden,
        config_hash=config,
        captured_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )


def save_baseline(snap):
    BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BASELINE_PATH.write_text(json.dumps(snap.to_dict(), indent=2))


def load_baseline():
    return BenchmarkSnapshot.from_dict(json.loads(BASELINE_PATH.read_text()))


class RegressionError(Exception):
    pass


def assert_no_regression(baseline, current):
    if current.test_passed < baseline.test_passed:
        raise RegressionError(
            f"Passed count decreased: {baseline.test_passed} → {current.test_passed}"
        )
    if current.test_failed > baseline.test_failed:
        raise RegressionError(
            f"Failed count increased: {baseline.test_failed} → {current.test_failed}"
        )
    changed = [
        f for f, h in baseline.golden_hashes.items()
        if f in current.golden_hashes and current.golden_hashes[f] != h
    ]
    if changed:
        raise RegressionError(f"{len(changed)} golden changed: {changed[:5]}")
    if current.config_hash != baseline.config_hash:
        raise RegressionError(f"Config changed")
    print(f"OK: {current.test_passed} passed, {current.test_failed} failed")


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "capture"
    if cmd == "capture":
        snap = capture_baseline()
        save_baseline(snap)
        print(f"\nBaseline saved: {BASELINE_PATH}")
        print(f"Passed: {snap.test_passed}, Failed: {snap.test_failed}")
    elif cmd == "check":
        baseline = load_baseline()
        current = capture_baseline()
        try:
            assert_no_regression(baseline, current)
        except RegressionError as e:
            print(f"REGRESSION: {e}")
            sys.exit(1)
