"""RunContext — per-run trace logger. Fail-safe, never crashes pipeline."""
import json
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat()


class RunContext:
    """Logs stage start/end/fail to trace.jsonl. Fail-safe on all writes."""

    def __init__(self, run_id: str, log_dir):
        self.run_id = run_id
        self.log_dir = Path(log_dir)
        from src.fde.core.atomic import RunLock
        self._lock = RunLock(self.log_dir).acquire()      # one writer per run dir (raises RunLockedError)
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            self.log_path = self.log_dir / "trace.jsonl"
            if self.log_path.exists():
                self.log_path.unlink()
        except Exception:
            self.log_path = None
        self.start_time = time.perf_counter()
        self.current_stage = None
        self.current_start = None
        self.current_row = None
        self._write({"event": "run_start", "run_id": run_id, "ts": _now()})

    def _write(self, record):
        if not self.log_path:
            return
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str, ensure_ascii=False) + "\n")
        except Exception as e:
            try:
                print(f"[OBS_FAIL] {e}", file=sys.stderr)
            except Exception:
                pass

    def enter(self, name: str, **ctx):
        self.current_stage = name
        self.current_start = time.perf_counter()
        self._write({"event": "stage_start", "stage": name, "ts": _now(), **ctx})

    def exit(self, name: str, rows_in=None, rows_out=None, **detail):
        elapsed = (time.perf_counter() - self.current_start) * 1000 if self.current_start else 0
        self._write({
            "event": "stage_end", "stage": name,
            "elapsed_ms": round(elapsed, 2),
            "rows_in": rows_in or 0, "rows_out": rows_out or 0,
            "detail": detail, "ts": _now(),
        })
        self.current_stage = None
        self.current_start = None

    def set_row(self, source_row):
        self.current_row = source_row

    def fail(self, exc: Exception):
        stage = self.current_stage or "unknown"
        elapsed = (time.perf_counter() - self.current_start) * 1000 if self.current_start else 0
        self._write({
            "event": "stage_fail", "stage": stage,
            "elapsed_ms": round(elapsed, 2),
            "current_row": self.current_row,
            "exception": self._capture(exc),
            "ts": _now(),
        })

    def _capture(self, exc):
        frames = []
        tb = exc.__traceback__
        for frame in traceback.extract_tb(tb)[-6:]:
            frames.append({
                "file": frame.filename.split("/")[-1],
                "line": frame.lineno,
                "func": frame.name,
                "code": (frame.line or "").strip()[:120],
            })
        return {
            "type": type(exc).__name__,
            "msg": str(exc)[:500],
            "stage": self.current_stage,
            "current_row": self.current_row,
            "frames": frames,
        }

    def close(self, gate=None):
        elapsed = (time.perf_counter() - self.start_time) * 1000
        self._write({
            "event": "run_end", "run_id": self.run_id,
            "elapsed_ms": round(elapsed, 2),
            "gate": gate, "ts": _now(),
        })
        lock = getattr(self, "_lock", None)
        if lock is not None:
            lock.release()


class NoopContext:
    """No-op fallback — used when tracing is off."""
    def enter(self, *a, **kw): pass
    def exit(self, *a, **kw): pass
    def set_row(self, r): pass
    def fail(self, e): pass
    def close(self, gate=None): pass
