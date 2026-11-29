"""Ensure only one live trading engine runs against the account at a time.

Two engines on the same Bybit account would act on the same signals twice
(double-sized entries, conflicting closes). The lock is an OS-level flock on a
file, so it is released automatically when the process exits for any reason,
including kill -9 or a closed terminal; there is no stale lock to clean up.
"""
from __future__ import annotations

import fcntl
import os
from pathlib import Path

DEFAULT_LOCK_PATH = Path(__file__).resolve().parents[2] / ".live_trader.lock"


class AlreadyRunningError(RuntimeError):
    def __init__(self, pid: str):
        self.pid = pid
        super().__init__(f"another live trader is already running (PID {pid or 'unknown'})")


class SingleInstanceLock:
    def __init__(self, path: str | os.PathLike = DEFAULT_LOCK_PATH):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> None:
        fh = open(self.path, "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            pid = fh.read().strip()
            fh.close()
            raise AlreadyRunningError(pid) from None
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self._fh = fh

    def release(self) -> None:
        if self._fh is not None:
            fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None

    def __enter__(self) -> "SingleInstanceLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()
