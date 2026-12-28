"""Salesforce REST calls: one host, checked paging, mapped errors, and the daily budget."""

from __future__ import annotations

import re
from datetime import datetime
from types import TracebackType
from typing import Any, Self

import httpx

from app.domains.connectors.providers.salesforce.config import SalesforceConfig
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_VERSION = "v64.0"
_BASE = f"/services/data/{API_VERSION}"
_TIMEOUT_SECONDS = 60.0
_MAX_RESPONSE_BYTES = 64 * 1024 * 1024
_MAX_QUERY_PAGES = 500
# The allowance is a rolling 24 hours, so waiting an hour frees some of it.
_BUDGET_WAIT_SECONDS = 3600
_NEXT_RECORDS = re.compile(r"/services/data/v\d{2,3}\.0/query/[A-Za-z0-9]{15,18}-\d{1,10}")
_USAGE = re.compile(r"(?:^|[;,\s])api-usage=(\d+)/(\d+)")
_OBJECT_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")


class SalesforceClient:
    """For one adapter call; the token goes to ``config.origin`` only."""

    def __init__(
        self, config: SalesforceConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._stop_percent = config.stop_percent
        self._http = httpx.AsyncClient(
            base_url=config.origin,
            headers={
                "Authorization": f"Bearer {config.access_token}",
                "Accept": "application/json",
            },
            timeout=_TIMEOUT_SECONDS,
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def object_names(self) -> list[str]:
        answer = await self._get(f"{_BASE}/sobjects")
        entries = answer.get("sobjects")
        if not isinstance(entries, list):
            raise ConnectorProviderUnavailableError("Salesforce object list is incomplete")
        return [entry["name"] for entry in entries if entry.get("queryable")]

    async def describe(self, name: str) -> dict[str, Any]:
        answer = await self._get(f"{_BASE}/sobjects/{_checked_name(name)}/describe")
        if not isinstance(answer.get("fields"), list):
            raise ConnectorProviderUnavailableError("Salesforce object description is incomplete")
        return answer

    async def deleted(self, name: str, start: datetime, end: datetime) -> dict[str, Any]:
        answer = await self._get(
            f"{_BASE}/sobjects/{_checked_name(name)}/deleted/",
            {
                "start": start.isoformat(timespec="seconds"),
                "end": end.isoformat(timespec="seconds"),
            },
        )
        if not isinstance(answer.get("deletedRecords"), list):
            raise ConnectorProviderUnavailableError("Salesforce deletion list is incomplete")
        return answer

    async def query(self, soql: str) -> list[dict[str, Any]]:
        """All rows of a query. A part that is missing raises; rows are never dropped."""
        rows: list[dict[str, Any]] = []
        visited: set[str] = set()
        answer = await self._get(f"{_BASE}/query", {"q": soql})
        while True:
            records = answer.get("records")
            if not isinstance(records, list) or not isinstance(answer.get("done"), bool):
                raise ConnectorProviderUnavailableError("Salesforce query answer is incomplete")
            rows.extend(records)
            if answer["done"]:
                break
            path = answer.get("nextRecordsUrl")
            if not isinstance(path, str) or _NEXT_RECORDS.fullmatch(path) is None:
                raise ConnectorProviderUnavailableError("Salesforce next page link is not valid")
            if path in visited or len(visited) >= _MAX_QUERY_PAGES:
                raise ConnectorProviderUnavailableError("Salesforce paging does not end")
            visited.add(path)
            answer = await self._get(path)
        if answer.get("totalSize") != len(rows):
            raise ConnectorProviderUnavailableError("Salesforce query answer is incomplete")
        return rows

    async def _get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        try:
            async with self._http.stream("GET", path, params=params) as response:
                body = bytearray()
                async for part in response.aiter_bytes():
                    body.extend(part)
                    if len(body) > _MAX_RESPONSE_BYTES:
                        raise ConnectorContentError("Salesforce answer is too large")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Salesforce is not reachable ({exc.__class__.__name__})"
            ) from None
        try:
            data = read_json(bytes(body))
        except ValueError:
            data = None
        if response.status_code != httpx.codes.OK:
            _raise_for_status(response, data)
        self._check_budget(response.headers)
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Salesforce answer is not readable")
        return data

    def _check_budget(self, headers: httpx.Headers) -> None:
        """Stop while the customer's other tools still have requests left."""
        match = _USAGE.search(headers.get("Sforce-Limit-Info", ""))
        if match is not None and int(match[1]) * 100 >= int(match[2]) * self._stop_percent:
            raise ConnectorRateLimitError(
                "Salesforce daily API usage reached the configured share",
                retry_after_seconds=_BUDGET_WAIT_SECONDS,
            )


def _checked_name(name: str) -> str:
    if _OBJECT_NAME.fullmatch(name) is None:
        raise ConnectorContentError("Salesforce object name is not valid")
    return name


def _raise_for_status(response: httpx.Response, data: Any) -> None:
    status = response.status_code
    entry = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
    raw = str(entry.get("errorCode") or "")
    code = raw if re.fullmatch(r"[A-Z0-9_]{1,64}", raw) else "no code"
    if status == httpx.codes.UNAUTHORIZED:
        raise ConnectorAuthError("Salesforce rejected the access token")
    if code == "REQUEST_LIMIT_EXCEEDED":
        raise ConnectorRateLimitError(
            "Salesforce API limit is used up", retry_after_seconds=_BUDGET_WAIT_SECONDS
        )
    raise_for_rate_limit(status, response.headers)
    if status == httpx.codes.FORBIDDEN:
        raise ConnectorPermissionError(f"Salesforce denied access ({code})")
    if status in (httpx.codes.BAD_REQUEST, httpx.codes.NOT_FOUND):
        raise ConnectorContentError(f"Salesforce rejected the request ({code})")
    raise ConnectorProviderUnavailableError(f"Salesforce returned HTTP {status}")
