"""Entry point of a page worker: ``python -P -m <this module> <parent pid>``.

Sets the process up before anything else is imported: importing ``fitz`` prints to the standard
output, and any native library may, so the reply pipe is moved away from file descriptor 1
first, and the start timer also covers the imports.
"""

from __future__ import annotations

import ctypes
import os
import resource
import signal
import sys

# Imports and opening the file; the timer of each page replaces it.
START_TIMEOUT_SECONDS = 60.0
_PR_SET_PDEATHSIG = 1


def end_with_parent(parent: int) -> bool:
    """On Linux, have the kernel kill this process when its parent ends, also inside native
    code. False when the parent is gone already. Elsewhere end of input has to do."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
    # After the call: a parent that ended before it would never raise the signal.
    return os.getppid() == parent


def main() -> int:
    if not end_with_parent(int(sys.argv[1])):
        return 0
    # The default action ends the process, also inside native code.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.setitimer(signal.ITIMER_REAL, START_TIMEOUT_SECONDS)
    # Ctrl-C reaches the whole foreground group; the parent decides when a child stops.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)

    from app.workers.ingestion.page_workers.child import serve

    try:
        return serve(sys.stdin.buffer, replies)
    except BrokenPipeError:
        return 0  # the task is gone


if __name__ == "__main__":  # pragma: no cover - runs in the child process
    raise SystemExit(main())
