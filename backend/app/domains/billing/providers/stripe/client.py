"""Minimal Stripe HTTPS client on ``httpx`` (no SDK).

* ``Authorization: Bearer <secret key>`` and a pinned ``Stripe-Version`` on every request.
* Bodies are form-encoded with Stripe's nested-key syntax (``metadata[organization_id]``,
  ``items[0][price]``).
* Every ``POST`` carries an ``Idempotency-Key``, so a retried POST never repeats an effect.
* ``tenacity`` retries only ``429`` and ``5xx`` (all calls are idempotent: GETs by nature,
  POSTs by key). Transport errors and other statuses fail at once.
* Failures become :class:`PaymentProviderError` with a fixed code and the status; the
  provider's response body is never logged, kept, or returned.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.core.logging import get_logger
from app.domains.billing.providers.base import PaymentProviderError

_logger = get_logger("billing.stripe.client")

FormValue = str | int | bool | None | Mapping[str, Any] | list[Any]


def encode_form(
    params: Mapping[str, FormValue], prefix: str | None = None
) -> list[tuple[str, str]]:
    """Flatten nested dicts and lists to Stripe's bracket form keys; ``None`` is skipped."""
    pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        pairs.extend(_encode_value(name, value))
    return pairs


def _encode_value(name: str, value: Any) -> list[tuple[str, str]]:
    if value is None:
        return []
    if isinstance(value, bool):
        return [(name, "true" if value else "false")]
    if isinstance(value, Mapping):
        return encode_form(value, prefix=name)
    if isinstance(value, list):
        pairs: list[tuple[str, str]] = []
        for index, item in enumerate(value):
            pairs.extend(_encode_value(f"{name}[{index}]", item))
        return pairs
    return [(name, str(value))]


class _RetryableStatus(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def _error_for_status(status: int) -> PaymentProviderError:
    if status == 404:
        return PaymentProviderError("provider_not_found", status=status)
    if status == 429:
        return PaymentProviderError("provider_rate_limited", status=status)
    if status >= 500:
        return PaymentProviderError("provider_unavailable", status=status)
    return PaymentProviderError("provider_rejected", status=status)


def response_date(response: httpx.Response) -> datetime:
    """The provider's ``Date`` header (when the state was observed), else now."""
    raw = response.headers.get("date")
    if raw:
        try:
            parsed = parsedate_to_datetime(raw)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            pass
    return datetime.now(UTC)


class StripeClient:
    def __init__(
        self,
        *,
        secret_key: str,
        api_base: str,
        api_version: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 3,
        retry_wait_seconds: float = 0.5,
    ) -> None:
        self._secret_key = secret_key
        self._api_base = api_base.rstrip("/")
        self._api_version = api_version
        self._timeout = timeout_seconds
        self._transport = transport
        self._max_attempts = max(1, max_attempts)
        self._retry_wait = max(0.0, retry_wait_seconds)

    def _headers(self, idempotency_key: str | None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._secret_key}",
            "Stripe-Version": self._api_version,
            "Accept": "application/json",
        }
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def get(
        self, path: str, *, params: Mapping[str, FormValue] | None = None
    ) -> tuple[dict[str, Any], datetime]:
        return await self._request("GET", path, params=params, idempotency_key=None)

    async def post(
        self,
        path: str,
        *,
        data: Mapping[str, FormValue] | None = None,
        idempotency_key: str,
    ) -> tuple[dict[str, Any], datetime]:
        if not idempotency_key:
            raise ValueError("every Stripe POST needs an idempotency key")
        return await self._request("POST", path, params=data, idempotency_key=idempotency_key)

    async def delete(self, path: str, *, idempotency_key: str) -> tuple[dict[str, Any], datetime]:
        return await self._request("DELETE", path, params=None, idempotency_key=idempotency_key)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, FormValue] | None,
        idempotency_key: str | None,
    ) -> tuple[dict[str, Any], datetime]:
        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._max_attempts),
            wait=wait_exponential(multiplier=self._retry_wait, max=4 * self._retry_wait),
            retry=retry_if_exception(lambda exc: isinstance(exc, _RetryableStatus)),
            reraise=True,
        )
        try:
            async for attempt in retrying:
                with attempt:
                    return await self._send_once(
                        method, path, params=params, idempotency_key=idempotency_key
                    )
        except _RetryableStatus as exc:
            raise _error_for_status(exc.status) from None
        raise PaymentProviderError("provider_unavailable")  # pragma: no cover - unreachable

    async def _send_once(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, FormValue] | None,
        idempotency_key: str | None,
    ) -> tuple[dict[str, Any], datetime]:
        pairs = encode_form(params or {})
        request_kwargs: dict[str, Any] = {"headers": self._headers(idempotency_key)}
        if method == "GET":
            request_kwargs["params"] = pairs
        elif pairs:
            request_kwargs["content"] = urlencode(pairs).encode("ascii")
            request_kwargs["headers"]["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            async with httpx.AsyncClient(
                base_url=self._api_base, timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.request(method, path, **request_kwargs)
        except httpx.HTTPError as exc:
            _logger.warning(
                "billing.stripe.transport_error", method=method, error=type(exc).__name__
            )
            raise PaymentProviderError("provider_unavailable") from None
        status = response.status_code
        if status == 429 or status >= 500:
            _logger.warning("billing.stripe.retryable_status", method=method, status=status)
            raise _RetryableStatus(status)
        if status >= 400:
            _logger.warning("billing.stripe.request_rejected", method=method, status=status)
            raise _error_for_status(status)
        try:
            body = response.json()
        except ValueError:
            raise PaymentProviderError("invalid_provider_response", status=status) from None
        if not isinstance(body, dict):
            raise PaymentProviderError("invalid_provider_response", status=status)
        return body, response_date(response)
