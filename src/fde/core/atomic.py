"""Crash-safe, concurrency-safe file primitives.

* atomic_write_*: write to a temp file in the same directory, fsync, os.replace -> a reader (or a crash)
  never sees a half-written manifest or parquet.
* RunLock: one writer per run directory. PID-stamped lock file; a lock held by a dead process (or by THIS
  process, re-entrantly) is taken over; a lock held by a live foreign process raises RunLockedError.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path


class RunLockedError(RuntimeError):
    pass


def atomic_write_bytes(path, data: bytes) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def atomic_write_text(path, text: str, encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(path, text.encode(encoding))


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:                       # e.g. Windows: cannot probe -> caller falls back to lock age
        return True
    return True


class RunLock:
    STALE_SECONDS = 3600

    def __init__(self, directory, name: str = ".run.lock"):
        self.path = Path(directory) / name
        self.held = False

    def acquire(self) -> "RunLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w") as f:
                    f.write(str(os.getpid()))
                self.held = True
                return self
            except FileExistsError:
                try:
                    holder = int(self.path.read_text().strip() or 0)
                    age = time.time() - self.path.stat().st_mtime
                except (OSError, ValueError):
                    holder, age = 0, 0
                if holder == os.getpid() or not _pid_alive(holder) or age > self.STALE_SECONDS:
                    try:
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
                    continue                              # take over and retry
                raise RunLockedError(f"{self.path.parent} is being written by pid {holder}")
        raise RunLockedError(f"could not acquire {self.path}")

    def release(self) -> None:
        if self.held:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self.held = False

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
