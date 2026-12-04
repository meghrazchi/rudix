"""Async HTTP client of the Rust document-processing service ``docproc`` (R15-03).

One call is one ``POST /v1/<operation>`` with a freshly signed token per attempt. Retries
with exponential backoff cover ``429`` (``Retry-After`` honoured up to the cap), retryable
``5xx``, timeouts, and connection errors; the ``request_id`` stays the same across attempts
so the service can key its result object on it. ``call_budget_seconds`` bounds the whole call
(every attempt and backoff): past it the call fails with ``timeout``. A per-process circuit
breaker stops calling after repeated failures. Every failure is a ``DocprocError`` with a fixed message and a
``reason`` label (the engine switch's fallback reason); nothing echoes tokens, object keys,
options, or response bodies.

Build clients with ``app.clients.factory.create_docproc_client``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.clients.docproc_token import DocprocOperation, issue_token
from app.core.logging import get_logger
from app.core.metrics_docproc import record_docproc_client_call

logger = get_logger("clients.docproc")

# Service error code -> fallback reason (services/docproc/README.md "HTTP contract").
_CODE_REASONS: dict[str, str] = {
    "unauthorized": "rejected",
    "forbidden": "rejected",
    "invalid_request": "rejected",
    "payload_too_large": "rejected",
    "object_not_found": "rejected",
    "busy": "busy",
    "timeout": "timeout",
    "not_implemented": "not_implemented",
    "storage_unavailable": "unavailable",
    "internal": "internal",
    # R15-05: the PDF cannot be opened. Encrypted ends the stage (PDF_ENCRYPTED); malformed
    # runs the Python path, which repairs more files.
    "pdf_encrypted": "pdf_encrypted",
    "pdf_malformed": "pdf_malformed",
}
# Reasons worth another attempt and counted by the circuit breaker.
RETRYABLE_REASONS = frozenset({"busy", "timeout", "unavailable", "internal", "bad_response"})


class DocprocError(Exception):
    """A docproc call that produced no usable result. ``str()`` is a fixed safe message."""

    def __init__(
        self,
        reason: str,
        *,
        code: str | None = None,
        status: int | None = None,
        attempts: int = 0,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"docproc call failed: {reason}")
        self.reason = reason
        self.code = code or reason
        self.status = status
        self.attempts = attempts
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.reason in RETRYABLE_REASONS


@dataclass(frozen=True)
class DocprocJob:
    """One operation on one stored object. ``prefix`` scopes the token (``uploads/<org>/...``)."""

    operation: DocprocOperation
    organization_id: str
    document_id: str
    object_key: str
    prefix: str
    request_id: str
    options: Mapping[str, Any] = field(default_factory=dict)

    def body(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "organization_id": self.organization_id,
            "document_id": self.document_id,
            "object_key": self.object_key,
            "options": dict(self.options),
        }


@dataclass(frozen=True)
class DocprocResponse:
    request_id: str
    operation: DocprocOperation
    manifest: dict[str, Any]
    attempts: int


class CircuitBreaker:
    """Opens after ``threshold`` consecutive failed calls; after ``reset_seconds`` one call
    is let through (half open) and its outcome closes or re-opens the circuit.

    Only retryable failures (busy, timeout, unavailable, internal, bad response) count. A
    non-retryable answer (``4xx``, ``501``) proves the service is reachable, so the client
    reports it as a success: it resets the count and closes a half-open circuit."""

    def __init__(
        self,
        *,
        threshold: int,
        reset_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.threshold = threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self.failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        return self._opened_at is not None

    def allow(self) -> bool:
        if self._opened_at is None:
            return True
        now = self._clock()
        if now - self._opened_at >= self.reset_seconds:
            # Half open: this caller probes; others keep falling back until it reports.
            self._opened_at = now
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self._opened_at = self._clock()


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After", "").strip()
    if value.isdigit():
        return float(value)
    return None


def _error_from_response(response: httpx.Response, attempts: int) -> DocprocError:
    code: str | None = None
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            code = error["code"]
    except ValueError:
        code = None
    reason = _CODE_REASONS.get(code or "")
    if reason is None:
        reason = "internal" if response.status_code >= 500 else "rejected"
    if response.status_code == 429:
        reason = "busy"
    return DocprocError(
        reason,
        code=code,
        status=response.status_code,
        attempts=attempts,
        retry_after=_retry_after(response),
    )


def _parse_success(response: httpx.Response, job: DocprocJob, attempts: int) -> DocprocResponse:
    try:
        payload = response.json()
    except ValueError as exc:
        raise DocprocError("bad_response", status=200, attempts=attempts) from exc
    if (
        not isinstance(payload, dict)
        or payload.get("operation") != job.operation.value
        or payload.get("request_id") != job.request_id
        or not isinstance(payload.get("manifest"), dict)
    ):
        raise DocprocError("bad_response", status=200, attempts=attempts)
    return DocprocResponse(
        request_id=job.request_id,
        operation=job.operation,
        manifest=payload["manifest"],
        attempts=attempts,
    )


class DocprocClient:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        secret: bytes,
        token_ttl_seconds: int,
        max_retries: int,
        backoff_seconds: float,
        backoff_max_seconds: float,
        breaker: CircuitBreaker,
        call_budget_seconds: float,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._http = http
        self._secret = secret
        self._token_ttl_seconds = token_ttl_seconds
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds
        self._backoff_max_seconds = backoff_max_seconds
        self._breaker = breaker
        self._call_budget_seconds = call_budget_seconds
        self._clock = clock
        self._sleep = sleep

    async def __aenter__(self) -> DocprocClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _backoff(self, retry_index: int, retry_after: float | None) -> float:
        delay = self._backoff_seconds * float(2**retry_index)
        if retry_after is not None:
            delay = max(delay, retry_after)
        return min(delay, self._backoff_max_seconds)

    async def _attempt(self, job: DocprocJob, attempts: int) -> DocprocResponse:
        token = issue_token(
            operation=job.operation,
            organization_id=job.organization_id,
            document_id=job.document_id,
            prefix=job.prefix,
            secret=self._secret,
            now=int(self._clock()),
            ttl_seconds=self._token_ttl_seconds,
        )
        try:
            response = await self._http.post(
                job.operation.path,
                json=job.body(),
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TimeoutException as exc:
            raise DocprocError("timeout", attempts=attempts) from exc
        except httpx.HTTPError as exc:
            raise DocprocError("unavailable", attempts=attempts) from exc
        if response.status_code != 200:
            raise _error_from_response(response, attempts)
        return _parse_success(response, job, attempts)

    async def run(self, job: DocprocJob, *, max_retries: int | None = None) -> DocprocResponse:
        """Run ``job``; raises ``DocprocError`` when no attempt produced a result."""
        operation = job.operation.value
        if not self._breaker.allow():
            record_docproc_client_call(operation, "circuit_open")
            raise DocprocError("circuit_open")
        retries = self._max_retries if max_retries is None else max_retries
        attempts = 0
        try:
            async with asyncio.timeout(self._call_budget_seconds):
                while True:
                    attempts += 1
                    try:
                        result = await self._attempt(job, attempts)
                    except DocprocError as error:
                        if error.retryable and attempts <= retries:
                            record_docproc_client_call(operation, "retry")
                            await self._sleep(self._backoff(attempts - 1, error.retry_after))
                            continue
                        self._finish_failed(job, error)
                        raise
                    self._breaker.record_success()
                    record_docproc_client_call(operation, "ok")
                    return result
        except TimeoutError:
            budget_error = DocprocError("timeout", attempts=attempts)
            self._finish_failed(job, budget_error)
            raise budget_error from None

    def _finish_failed(self, job: DocprocJob, error: DocprocError) -> None:
        if error.retryable:
            self._breaker.record_failure()
        else:
            self._breaker.record_success()
        record_docproc_client_call(job.operation.value, "error")
        logger.warning(
            "docproc.call.failed",
            operation=job.operation.value,
            reason=error.reason,
            code=error.code,
            status=error.status,
            attempts=error.attempts,
            request_id=job.request_id,
            organization_id=job.organization_id,
            document_id=job.document_id,
        )


_breaker: CircuitBreaker | None = None


def get_docproc_breaker(*, threshold: int, reset_seconds: float) -> CircuitBreaker:
    """The process-wide breaker (shared by every client of this worker process)."""
    global _breaker
    if _breaker is None:
        _breaker = CircuitBreaker(threshold=threshold, reset_seconds=reset_seconds)
    return _breaker


def reset_docproc_breaker() -> None:
    global _breaker
    _breaker = None
