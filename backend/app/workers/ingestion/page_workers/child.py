"""The page worker process (started by ``entry.py``).

Protocol, one JSON value per line. The first request describes the job; the child answers
``{"ready": true}`` or ``{"error": "<exception class>"}``. Every further request is
``{"pages": [numbers]}``, answered by ``{"pages": [results], "last": bool}``; ``last`` means
the child exits because its peak memory passed the limit. End of input ends the child.

Replies carry document text, so they only go to the pipe: whatever native libraries print is
sent to the discarded standard error, and core dumps are off (``entry.py``).
"""

from __future__ import annotations

import json
import resource
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

import fitz  # type: ignore[import-untyped]

from app.domains.documents.extraction.pdf_engine import PdfExtractionStream
from app.domains.documents.services.ocr_service import recognize_page
from app.workers.ingestion.page_workers.codec import encode_ocr_page, encode_pdf_page

OCR = "ocr"
PDF = "pdf"
_PROC_STATUS = Path("/proc/self/status")

PageHandler = Callable[[int], dict[str, Any]]


def open_job(job: dict[str, Any]) -> PageHandler:
    path = Path(job["path"])
    if job["kind"] == OCR:
        document = fitz.open(path)
        languages, dpi = list(job["languages"]), int(job["dpi"])
        return lambda number: encode_ocr_page(
            recognize_page(document, number, languages=languages, dpi=dpi)
        )
    stream = PdfExtractionStream(path, **job["options"])
    return lambda number: encode_pdf_page(stream.extract_page(number))


def peak_rss_mb() -> float:
    """Peak memory of this process. On Linux ``ru_maxrss`` starts at the peak of the parent
    that started it, so a large worker would replace its page processes after every batch;
    ``VmHWM`` counts only this process."""
    try:
        for line in _PROC_STATUS.read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass  # no /proc: not Linux
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _reply(replies: IO[bytes], value: dict[str, Any]) -> None:
    replies.write(json.dumps(value).encode("ascii") + b"\n")
    replies.flush()


def serve(requests: IO[bytes], replies: IO[bytes]) -> int:
    first = requests.readline()
    if not first:
        return 0
    job = json.loads(first)
    try:
        handler = open_job(job)
    except Exception as exc:
        _reply(replies, {"error": type(exc).__name__})
        return 1
    signal.setitimer(signal.ITIMER_REAL, 0)
    _reply(replies, {"ready": True})
    timeout, max_rss_mb = float(job["page_timeout_seconds"]), float(job["max_rss_mb"])
    while line := requests.readline():
        pages = []
        for number in json.loads(line)["pages"]:
            # The default action of SIGALRM ends the process, also inside native code where a
            # Python handler would not run; the parent then treats the page as timed out.
            signal.setitimer(signal.ITIMER_REAL, timeout)
            pages.append(handler(number))
        signal.setitimer(signal.ITIMER_REAL, 0)
        last = peak_rss_mb() > max_rss_mb
        _reply(replies, {"pages": pages, "last": last})
        if last:
            return 0
    return 0
