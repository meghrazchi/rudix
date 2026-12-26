"""Which database errors are worth a retry, and which would fail forever (R19-03).

The engine works through an organization's activity in order, in one transaction per batch. An
error that comes back on every retry would stop the organization for good, so the engine
isolates it in a savepoint, counts it, and goes on. An error that a retry can cure (a lost
connection, a deadlock, a full server) must roll the batch back instead: skipping there would
lose detections.
"""

from __future__ import annotations

from sqlalchemy.exc import DataError, DBAPIError, IntegrityError

# Connection, transaction rollback, insufficient resources, operator intervention.
_TRANSIENT_CLASSES = ("08", "40", "53", "57")
_LOCK_NOT_AVAILABLE = "55P03"
# The statement ran into its own time limit: it will again.
_QUERY_CANCELED = "57014"
_DATA_CLASSES = ("22", "23")


def _sqlstate(exc: DBAPIError) -> str:
    return str(getattr(exc.orig, "sqlstate", None) or "")


def is_transient(exc: Exception) -> bool:
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    if not isinstance(exc, DBAPIError):
        return False
    state = _sqlstate(exc)
    if exc.connection_invalidated or state == _LOCK_NOT_AVAILABLE:
        return True
    return state.startswith(_TRANSIENT_CLASSES) and state != _QUERY_CANCELED


def is_data_error(exc: Exception) -> bool:
    """The values themselves are refused, so the same row fails every time."""
    if isinstance(exc, (DataError, IntegrityError, ValueError, TypeError, KeyError)):
        return True
    return isinstance(exc, DBAPIError) and _sqlstate(exc).startswith(_DATA_CLASSES)
