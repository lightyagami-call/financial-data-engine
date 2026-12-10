"""G6: Hash-chained audit log — immutable, tamper-evident."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


class GovernanceAuditLog:
    """
    Append-only, hash-chained log.
    Each entry contains prev_hash → hash chain. Tamper breaks chain.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._last_hash = self._load_last_hash()

    def _load_last_hash(self) -> str:
        if not self.path.exists():
            return "GENESIS"
        lines = [l for l in self.path.read_text().splitlines() if l.strip()]
        if not lines:
            return "GENESIS"
        try:
            last = json.loads(lines[-1])
            return last.get("hash", "GENESIS")
        except json.JSONDecodeError:
            return "GENESIS"

    def append(self, event_type: str, waiver_id: str, actor: str,
               details: dict | None = None) -> str:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "waiver_id": waiver_id,
            "actor": actor,
            "details": details or {},
            "prev_hash": self._last_hash,
        }
        payload = json.dumps(entry, sort_keys=True)
        new_hash = hashlib.sha256(
            (self._last_hash + payload).encode()
        ).hexdigest()

        entry["hash"] = new_hash
        with self.path.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        self._last_hash = new_hash
        return new_hash

    def verify_chain(self) -> tuple[bool, str]:
        """Verify hash chain. Returns (is_valid, error_message)."""
        if not self.path.exists():
            return True, "Empty log (nothing to verify)"
        lines = [l for l in self.path.read_text().splitlines() if l.strip()]
        prev = "GENESIS"
        for i, line in enumerate(lines, start=1):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                return False, f"Line {i}: invalid JSON"
            if entry.get("prev_hash") != prev:
                return False, f"Line {i}: prev_hash mismatch (chain broken)"
            # Recompute hash
            check_entry = {k: v for k, v in entry.items() if k != "hash"}
            payload = json.dumps(check_entry, sort_keys=True)
            expected = hashlib.sha256(
                (prev + payload).encode()
            ).hexdigest()
            if entry.get("hash") != expected:
                return False, f"Line {i}: hash mismatch (tampered)"
            prev = entry["hash"]
        return True, f"Chain valid ({len(lines)} entries)"
