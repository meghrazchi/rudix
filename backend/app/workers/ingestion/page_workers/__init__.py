"""Page-parallel OCR and PDF extraction in bounded child processes.

PyMuPDF is not thread-safe and holds the GIL for a whole page, so pages can only run in
parallel in processes. A stage starts a few short-lived children (``child.py``) with
``subprocess`` (never ``multiprocessing``: Celery's prefork children are daemonic and may not
fork workers, and a plain fork of a threaded process is unsafe on macOS). ``pool.py`` hands
out pages and yields the results in page order; ``slots.py`` holds the CPU budget shared by
all ingestion tasks of the host. The result is the same as the in-process path, which stays
the path for small documents, a budget of one CPU, and children that cannot start.

A child never outlives its task by more than the page it is working on: it reads its pages
from a pipe and exits when the pipe closes (a killed worker closes it), and a timer with the
default signal action ends it even inside native code.

``child.py``, ``codec.py`` and this module import no settings: a child gets a minimal
environment without credentials, because it parses untrusted files.
"""
