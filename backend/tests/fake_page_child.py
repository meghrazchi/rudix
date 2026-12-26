"""Stands in for ``page_workers/child.py`` in pool tests: same protocol, no PDF work.

The job names a state folder; ``behaviour`` maps a page number to what its process does.
``crash_once`` and ``slow_first`` use a marker file, so the next process behaves normally.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path


def _first_time(state: Path, page: int) -> bool:
    try:
        (state / f"seen-{page}").touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def main() -> None:
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    job = json.loads(sys.stdin.readline())
    state = Path(job["state"])
    (state / f"pid-{os.getpid()}").touch()
    if job.get("start") == "only_first" and len(list(state.glob("pid-*"))) > 1:
        raise SystemExit(3)
    if job.get("start") == "exit":
        raise SystemExit(3)
    if job.get("start") == "error":
        print(json.dumps({"error": "FileDataError"}), flush=True)
        return
    if job.get("start") == "hang":
        time.sleep(60)
    print(json.dumps({"ready": True}), flush=True)
    behaviour = job.get("behaviour", {})
    for line in sys.stdin:
        pages = json.loads(line)["pages"]
        for page in pages:
            action = behaviour.get(str(page))
            if action == "crash" or (action == "crash_once" and _first_time(state, page)):
                os.kill(os.getpid(), signal.SIGKILL)
            if action == "alarm":
                os.kill(os.getpid(), signal.SIGALRM)
            if action == "hang":
                (state / "hanging").touch()
                time.sleep(60)
            if action == "alarm_once" and _first_time(state, page):
                os.kill(os.getpid(), signal.SIGALRM)
            if action == "slow":
                time.sleep(0.3)
        last = bool(job.get("one_batch_per_process"))
        reply = {"pages": [{"page": p, "pid": os.getpid()} for p in pages], "last": last}
        print(json.dumps(reply), flush=True)
        if last:
            return


if __name__ == "__main__":
    main()
