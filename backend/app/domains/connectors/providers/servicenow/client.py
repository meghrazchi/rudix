"""Reads one page of a ServiceNow table: limits, error mapping, and checks of the answer.

Only ``GET`` on the Table API of the connection's own instance. Link headers and redirects
are never followed, so the token cannot reach another host.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.providers.servicenow.query import (
    SYS_ID,
    Condition,
    Row,
    encode,
    value_of,
)
from app.domains.connectors.providers.servicenow.settings import ServiceNowSettings
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

TIMEOUT_SECONDS = 60.0
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_UNCHECKED = (
    "ServiceNow did not apply the whole query to table '{table}'. Set the time zone of the "
    "connected account to GMT and let it query and sort this table (query_range access)"
)


class ResponseTooLargeError(ConnectorContentError):
    """The answer passed the size limit; ask for fewer rows."""


@dataclass(frozen=True)
class TablePage:
    rows: list[Row]
    # Rows matching the query before access rules hid any of them.
    total: int
    limit: int

    @property
    def is_last(self) -> bool:
        return self.total <= self.limit


def query_not_applied(table: str) -> ConnectorContentError:
    return ConnectorContentError(_UNCHECKED.format(table=table))


class ServiceNowClient:
    def __init__(
        self, settings: ServiceNowSettings, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(
            base_url=settings.base_url,
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {settings.access_token}",
                "Accept": "application/json",
            },
        )

    async def __aenter__(self) -> ServiceNowClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def get_rows(
        self,
        table: str,
        conditions: Sequence[Condition],
        *,
        fields: Sequence[str],
        order: Sequence[str],
        limit: int,
        descending: bool = False,
        display: bool = False,
    ) -> TablePage:
        """Rows that fulfil ``conditions``, in ``order``; anything else is an error.

        ServiceNow applies the limit before its access rules, so fewer rows than the limit,
        or none, does not mean the end. ``TablePage.is_last`` does.
        """
        checked = {*order, *(condition.field for condition in conditions), "sys_id"}
        response = await self._get(
            table,
            {
                "sysparm_query": encode(conditions, order, descending=descending),
                "sysparm_fields": ",".join(sorted({*fields, *checked})),
                "sysparm_limit": str(limit),
                "sysparm_display_value": "all" if display else "false",
                "sysparm_exclude_reference_link": "true",
                "sysparm_suppress_pagination_header": "true",
            },
        )
        rows = response[0]
        if not all(condition.accepts(row) for row in rows for condition in conditions):
            raise query_not_applied(table)
        keys = [tuple(value_of(row, name) or "" for name in order) for row in rows]
        if keys != sorted(keys, reverse=descending) or len(rows) > limit:
            raise query_not_applied(table)
        if any(SYS_ID.fullmatch(value_of(row, "sys_id") or "") is None for row in rows):
            raise ConnectorContentError("ServiceNow returned a record without a usable id")
        return TablePage(rows=rows, total=response[1], limit=limit)

    async def own_user_id(self) -> str | None:
        """The person whose token this is. The instance itself puts the id into the query."""
        rows, total = await self._get(
            "sys_user",
            {
                "sysparm_query": "sys_id=javascript:gs.getUserID()^active=true",
                "sysparm_fields": "sys_id,active,web_service_access_only",
                "sysparm_limit": "2",
                "sysparm_exclude_reference_link": "true",
                "sysparm_suppress_pagination_header": "true",
            },
        )
        # An instance that does not accept a part of a query leaves it out and answers with
        # more people. Then nobody is meant.
        if len(rows) != 1 or total != 1 or value_of(rows[0], "active") != "true":
            return None
        user_id = value_of(rows[0], "sys_id") or ""
        is_service = value_of(rows[0], "web_service_access_only") == "true"
        return user_id if SYS_ID.fullmatch(user_id) and not is_service else None

    async def _get(self, table: str, params: dict[str, str]) -> tuple[list[Row], int]:
        try:
            async with self._http.stream(
                "GET", f"/api/now/v2/table/{table}", params=params
            ) as response:
                _raise_for_status(response, table)
                body = bytearray()
                async for part in response.aiter_bytes():
                    body += part
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ResponseTooLargeError("ServiceNow answer is too large")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("ServiceNow could not be reached") from exc
        return _rows(bytes(body)), _total(response)


def _raise_for_status(response: httpx.Response, table: str) -> None:
    status = response.status_code
    raise_for_rate_limit(status, response.headers)
    if status == 200:
        return
    if status == 401:
        raise ConnectorAuthError("ServiceNow rejected the sign-in")
    if status == 403:
        raise ConnectorPermissionError(f"ServiceNow refused access to table '{table}'")
    if status in (400, 404):
        raise ConnectorContentError(f"ServiceNow could not answer for table '{table}'")
    # 202 (queued), redirects of a sleeping instance, and server errors: try again later.
    raise ConnectorProviderUnavailableError(f"ServiceNow answered with HTTP {status}")


def _rows(body: bytes) -> list[Row]:
    """The records; a page with an error next to its records is not complete."""
    try:
        data: Any = read_json(body)
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("ServiceNow did not answer with JSON") from exc
    result = data.get("result") if isinstance(data, dict) and not data.get("error") else None
    if not isinstance(result, list) or not all(isinstance(row, dict) for row in result):
        raise ConnectorProviderUnavailableError("ServiceNow sent an incomplete answer")
    return result


def _total(response: httpx.Response) -> int:
    raw = response.headers.get("X-Total-Count", "")
    if not raw.isdecimal():
        raise ConnectorContentError("ServiceNow did not send the number of matching records")
    return int(raw)
