from __future__ import annotations

import fcntl
import math
import time
from pathlib import Path
from types import TracebackType
from typing import TextIO


class FileLockTimeout(TimeoutError):
    pass


class FileLock:
    def __init__(
        self,
        path: str | Path,
        timeout_seconds: float = 10.0,
        poll_seconds: float = 0.05,
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds < 0:
            raise ValueError("timeout_seconds must be finite and >= 0")
        if not math.isfinite(poll_seconds) or poll_seconds <= 0:
            raise ValueError("poll_seconds must be finite and > 0")

        self.path = Path(path)
        self.timeout_seconds = timeout_seconds
        self.poll_seconds = poll_seconds
        self._handle: TextIO | None = None

    def __enter__(self) -> FileLock:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a+", encoding="utf-8")
        deadline = time.monotonic() + self.timeout_seconds

        while True:
            try:
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._handle.close()
                    self._handle = None
                    raise FileLockTimeout(f"timed out acquiring lock: {self.path}") from exc
                time.sleep(min(self.poll_seconds, remaining))
                if time.monotonic() >= deadline:
                    self._handle.close()
                    self._handle = None
                    raise FileLockTimeout(f"timed out acquiring lock: {self.path}") from exc

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._handle is None:
            return

        fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        self._handle.close()
        self._handle = None
