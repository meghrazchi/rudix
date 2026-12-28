"""Metrics and statistics of an evaluation run (1.8.0, R18-05).

Pure, typed functions (no I/O): per-item scoring in ``retrieval``, ``answer``, ``refusal`` and
``item``; aggregation with bootstrap intervals in ``bootstrap``, ``aggregate``, ``operations``
and ``report``. Every value carries the method that produced it (``METHOD_HEURISTIC`` now).
"""

METHOD_HEURISTIC = "heuristic"
METHOD_MEASURED = "measured"
REPORT_VERSION = 1
