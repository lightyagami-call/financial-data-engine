"""Input fingerprint — every run records what produced it."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def _hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_text(s):
    return hashlib.sha256(s.encode()).hexdigest()


def write_fingerprint(
    out_dir: Path,
    input_path: Path,
    config_source: str,
    coa_version: str,
    engine_version: str = "0.1.0",
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    fingerprint = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "input_hash": _hash_file(input_path),
        "input_name": input_path.name,
        "config_hash": _hash_text(config_source),
        "coa_version": coa_version,
        "engine_version": engine_version,
    }
    path = out_dir / "input_fingerprint.json"
    path.write_text(json.dumps(fingerprint, indent=2))
    return path
