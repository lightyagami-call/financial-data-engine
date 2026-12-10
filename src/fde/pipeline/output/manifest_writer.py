"""
HandoffManifest writer — doc §4.7.
Manifest ko JSON file mein likhta hai. Forecast engine sirf isse padhta hai.
"""

import hashlib
import json
from pathlib import Path
from src.fde.contract import HandoffManifest


def write_manifest(manifest: HandoffManifest, out_dir: Path) -> Path:
    """outputs/<run_id>/manifest.json — immutable per run."""
    out_dir.mkdir(parents=True, exist_ok=True)
    from src.fde.core.atomic import atomic_write_text
    path = out_dir / "manifest.json"
    payload = manifest.model_dump(mode="json")
    atomic_write_text(path, json.dumps(payload, indent=2, sort_keys=True))   # never a half-written manifest
    return path


def read_manifest(path: Path) -> HandoffManifest:
    """Round-trip: forecast engine yahi karega."""
    return HandoffManifest(**json.loads(path.read_text()))


def hash_file(path: Path) -> str:
    """input_hash ke liye — file ka sha256 (doc §4.7)."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_recipe(path: Path) -> str:
    """recipe_hash ke liye — mapping recipe ka sha256."""
    return hashlib.sha256(path.read_bytes()).hexdigest()
