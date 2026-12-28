"""Which errors of a run are temporary, and the code and plain sentence people get.

The type decides, never the text. Sentences of the connector exceptions are written by us
and shown as they are; everything else can hold addresses, parameters, or titles, so only a
fixed sentence is shown for it.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.domains.connectors.services.deadline import CallTimeoutError
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)
from app.workers.base_task import PermanentTaskError, TransientTaskError

_TEMPORARY_STATUS = frozenset({408, 409, 425, 429})
# connection, serialization and deadlock, resources, operator intervention, lock timeout
_TEMPORARY_SQLSTATES = ("08", "40", "53", "57", "55P03")


class SyncStoppedError(PermanentTaskError):
    """The engine ends the run: going on would loop, delete, or wait without end."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class NoProgressError(TransientTaskError):
    """The run committed nothing for ``CONNECTOR_SYNC_STALL_SECONDS``."""


def _is_database_outage(exc: Exception) -> bool:
    if isinstance(exc, OperationalError | PoolTimeoutError):
        return True
    if not isinstance(exc, DBAPIError):
        return False
    sqlstate: Any = getattr(exc.orig, "sqlstate", None)
    return exc.connection_invalidated or str(sqlstate or "").startswith(_TEMPORARY_SQLSTATES)


def is_temporary(exc: BaseException) -> bool:
    """Trying the same page again later can succeed."""
    if isinstance(exc, PermanentTaskError) or not isinstance(exc, Exception):
        return False
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status >= 500 or status in _TEMPORARY_STATUS
    # The time limit of the task says nothing about the item that was being handled.
    if isinstance(exc, SoftTimeLimitExceeded):
        return True
    # An answer that is no JSON is usually the error page of a proxy.
    if isinstance(exc, TransientTaskError | OSError | httpx.TransportError | json.JSONDecodeError):
        return True
    return _is_database_outage(exc)


def describe(exc: Exception) -> tuple[str, str]:
    """(error code, sentence) of an error that ends or pauses a run."""
    if isinstance(exc, SyncStoppedError):
        return exc.code, str(exc)
    if isinstance(exc, ConnectorAuthError):
        return "auth_error", str(exc)[:500] or "The source refused the sign-in."
    if isinstance(exc, ConnectorPermissionError):
        return "permission_denied", str(exc)[:200] or "permission denied"
    if isinstance(exc, NoProgressError):
        return "no_progress", str(exc)
    if isinstance(exc, CallTimeoutError):
        return "source_timeout", str(exc)
    if isinstance(exc, TransientTaskError):
        return "source_unavailable", str(exc)[:500] or "The source is not available."
    if isinstance(exc, PermanentTaskError):
        return "sync_error", str(exc)[:500] or "The source could not be read."
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if is_temporary(exc):
            return "source_unavailable", f"The source is not available (HTTP {status})."
        return "sync_error", f"The source refused the request (HTTP {status})."
    if _is_database_outage(exc):
        return "database_unavailable", "The database could not be reached."
    if is_temporary(exc):
        return "source_unavailable", "The source could not be reached."
    return "sync_error", f"Unexpected error ({type(exc).__name__})."
