"""One page worker process and its pipe (parent side)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

import app as app_package

_MODULE = "app.workers.ingestion.page_workers.entry"
_EXIT_SECONDS = 5.0
# One reply line; a longer one is treated as a broken child.
MAX_REPLY_BYTES = 256 * 1024 * 1024
# The only variables a child gets: no credentials, because it parses untrusted files.
_ENV_NAMES = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TESSDATA_PREFIX", "LD_LIBRARY_PATH")

CRASHED = "crashed"
TIMED_OUT = "timed_out"
UNAVAILABLE = "unavailable"
OPEN_FAILED = "open_failed"


class PageWorkersUnavailable(Exception):
    """No child can do this job; the caller runs the remaining pages in its own process.

    ``reason`` is ``unavailable`` (no process could start: an operator's problem) or
    ``open_failed`` (the process runs, but the file cannot be read: the user's file).
    """

    def __init__(self, error_type: str, reason: str = UNAVAILABLE) -> None:
        super().__init__(error_type)
        self.reason = reason


class ChildLost(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def child_command() -> list[str]:
    return [sys.executable, "-P", "-m", _MODULE, str(os.getpid())]


def child_env() -> dict[str, str]:
    env = {name: os.environ[name] for name in _ENV_NAMES if name in os.environ}
    root = str(Path(str(app_package.__file__)).resolve().parents[1])
    env["PYTHONPATH"] = root
    env["OMP_THREAD_LIMIT"] = "1"  # parallelism is per page; the budget counts processes
    return env


class Child:
    """A started process; ``open`` sends the job.

    On Linux the kernel ends the process when the thread that started it ends, so that
    thread must use and close it.
    """

    def __init__(self) -> None:
        try:
            self._process = subprocess.Popen(
                child_command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=child_env(),
            )
        except OSError as exc:
            raise PageWorkersUnavailable(type(exc).__name__) from exc
        self.finished = False

    def open(self, job: dict[str, Any]) -> None:
        try:
            ready = self._exchange(job)
        except ChildLost as exc:
            raise PageWorkersUnavailable(exc.reason) from exc
        if "error" in ready:
            raise PageWorkersUnavailable(str(ready["error"]), OPEN_FAILED)

    def pages(self, numbers: list[int]) -> list[dict[str, Any]]:
        reply = self._exchange({"pages": numbers})
        self.finished = bool(reply["last"])
        return list(reply["pages"])

    def _exchange(self, request: dict[str, Any]) -> dict[str, Any]:
        assert self._process.stdin is not None and self._process.stdout is not None
        try:
            self._process.stdin.write(json.dumps(request).encode("ascii") + b"\n")
            self._process.stdin.flush()
            line = self._process.stdout.readline(MAX_REPLY_BYTES)
            if line.endswith(b"\n"):
                return dict(json.loads(line))
        except (OSError, ValueError) as exc:  # a closed pipe, or a reply that is no JSON
            raise ChildLost(self._reason()) from exc
        raise ChildLost(self._reason())

    def _reason(self) -> str:
        self.kill()
        code = self._process.wait()
        return TIMED_OUT if code == -signal.SIGALRM else CRASHED

    def kill(self) -> None:
        # A child that already exited keeps its exit status; kill() is then a no-op.
        try:
            self._process.wait(timeout=0.05)
        except subprocess.TimeoutExpired:
            self._process.kill()

    def close(self) -> None:
        """End the child and reap it: end of input first, then a kill."""
        assert self._process.stdin is not None and self._process.stdout is not None
        for pipe in (self._process.stdin, self._process.stdout):
            with suppress(OSError):
                pipe.close()
        try:
            self._process.wait(timeout=_EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
