"""Read-only calls to one Dataverse environment.

The only POST goes to Microsoft's token endpoint (client credentials for this environment's
``.default`` scope). Everything else is a GET below ``/api/data/v9.2/`` of the environment the
admin typed in. Paging and change links are used only when they point to the same place, and
redirects are not followed, so neither the secret nor the token can reach another host.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.core.egress_guard import check_url_syntax
from app.domains.connectors.providers.dynamics_365.config import SignIn
from app.domains.connectors.providers.dynamics_365.registration import GUID
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

API_PATH = "/api/data/v9.2/"
LOGIN_ORIGIN = "https://login.microsoftonline.com"
TIMEOUT_SECONDS = 60.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_PAGES = 50
# How long a token is reused; Microsoft's live for about an hour.
TOKEN_SECONDS = 600
FORMATTED = "@OData.Community.Display.V1.FormattedValue"

Row = dict[str, Any]


class DynamicsNotFoundError(ConnectorContentError):
    """The table, column, or record does not exist (any more)."""


class DynamicsTooLargeError(ConnectorContentError):
    """The answer is larger than one call may bring."""


class DynamicsRequestError(ConnectorProviderUnavailableError):
    """Dataverse did not accept the request, such as an expired change link."""


@dataclass(frozen=True)
class RowPage:
    rows: list[Row]
    next_query: str | None
    delta_query: str | None


def checked_id(value: Any) -> str:
    """A Dataverse id in lower case; other values never reach a query or an item."""
    text = str(value or "").lower()
    if re.fullmatch(GUID, text) is None:
        raise ConnectorProviderUnavailableError("Dynamics 365 sent a record without a valid id.")
    return text


def build_query(**options: str) -> str:
    """``$name=value`` pairs, encoded once; links from Dataverse are kept as they came."""
    return "&".join(f"${name}={quote(value, safe="(),=;$'")}" for name, value in options.items())


def _check(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    if status == 401:
        raise ConnectorAuthError("Dynamics 365 rejected the sign-in. Connect again.")
    if status == 403:
        raise ConnectorPermissionError(
            "Dynamics 365 denied access. The app must be an application user of this environment "
            "with a security role that reads the chosen records, users, teams, and roles."
        )
    if status == 404:
        raise DynamicsNotFoundError("Dynamics 365 has no such table or record.")
    if status in (400, 410):
        raise DynamicsRequestError(f"Dynamics 365 did not accept a request ({status}).")
    if status != 200:
        raise ConnectorProviderUnavailableError(f"Dynamics 365 returned status {status}.")


def _check_token(status: int, headers: httpx.Headers) -> None:
    raise_for_rate_limit(status, headers)
    # Entra answers 400 or 401 for a wrong tenant, client, secret, or environment.
    if status in (400, 401, 403, 404):
        raise ConnectorAuthError(
            "Microsoft refused the sign-in. Check the tenant ID, the client ID, the client "
            "secret, and the environment address, then connect again."
        )
    if status != 200:
        raise ConnectorProviderUnavailableError(f"The Microsoft sign-in returned status {status}.")


class DynamicsClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        sign_in: SignIn,
        tokens: ScopedMemory[str],
        credential: dict[str, Any],
    ) -> None:
        self._http = http
        self._sign_in = sign_in
        self._tokens = tokens
        self._credential = credential
        # The shared syntax check of customer-given addresses, on top of the list of hosts.
        self._base = check_url_syntax(sign_in.origin, target="webhook", require_https=True)

    async def rows(self, entity_set: str, query: str, *prefer: str) -> RowPage:
        """One page of a table."""
        data = await self._get(entity_set, query, prefer)
        rows = data.get("value")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            # Skipping a broken row would look like a removed record.
            raise ConnectorProviderUnavailableError("The Dynamics 365 answer is not a list.")
        return RowPage(
            rows,
            self._own_query(data.get("@odata.nextLink"), entity_set),
            self._own_query(data.get("@odata.deltaLink"), entity_set),
        )

    async def all_rows(
        self, entity_set: str, query: str, *prefer: str, max_pages: int | None = None
    ) -> AsyncIterator[Row]:
        """Every row; never ends early without an error."""
        for _ in range(max_pages or MAX_PAGES):
            page = await self.rows(entity_set, query, *prefer)
            for row in page.rows:
                yield row
            if page.next_query is None:
                return
            query = page.next_query
        raise ConnectorProviderUnavailableError("A Dynamics 365 list has too many pages.")

    async def definition(self, logical_name: str, query: str) -> Row:
        return await self._get(f"EntityDefinitions(LogicalName='{logical_name}')", query, ())

    def _own_query(self, link: Any, entity_set: str) -> str | None:
        """The query of a link to the same table of the same environment."""
        if link is None:
            return None
        try:
            parts = urlsplit(str(link))
            port = parts.port
        except ValueError:
            parts, port = urlsplit(""), None
        if (
            parts.scheme != "https"
            or parts.netloc.lower() not in (self._sign_in.host, f"{self._sign_in.host}:443")
            or port not in (None, 443)
            or parts.path != f"{API_PATH}{entity_set}"
            or not parts.query
        ):
            raise ConnectorProviderUnavailableError(
                "Dynamics 365 sent a link to another address. It was not used."
            )
        return parts.query

    async def _get(self, path: str, query: str, prefer: tuple[str, ...]) -> Row:
        token, reused = await self._token()
        try:
            return await self._get_with(token, path, query, prefer)
        except ConnectorAuthError:
            self._tokens.pop(self._credential, self._sign_in.fingerprint)
            if not reused:
                raise
        # The kept token has ended: once more with a new one.
        token, _ = await self._token()
        return await self._get_with(token, path, query, prefer)

    async def _get_with(self, token: str, path: str, query: str, prefer: tuple[str, ...]) -> Row:
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "OData-MaxVersion": "4.0",
            "OData-Version": "4.0",
            "If-None-Match": "null",
        }
        if prefer:
            headers["Prefer"] = ",".join(prefer)
        url = f"{self._base}{API_PATH}{path}?{query}"
        return await self._send("GET", url, headers, None)

    async def _token(self) -> tuple[str, bool]:
        """The access token, and whether it was used before."""
        key = self._sign_in.fingerprint
        known = self._tokens.get(self._credential, key)
        if known is not None:
            return known, True
        answer = await self._send(
            "POST",
            f"{LOGIN_ORIGIN}/{self._sign_in.tenant_id}/oauth2/v2.0/token",
            {"Accept": "application/json"},
            {
                "grant_type": "client_credentials",
                "client_id": self._sign_in.client_id,
                "client_secret": self._sign_in.client_secret,
                "scope": f"{self._sign_in.origin}/.default",
            },
        )
        token, seconds = answer.get("access_token"), answer.get("expires_in")
        if not isinstance(token, str) or not token:
            raise ConnectorProviderUnavailableError("The Microsoft sign-in sent no token.")
        if isinstance(seconds, int) and seconds > TOKEN_SECONDS:
            self._tokens.put(self._credential, key, token)
        return token, False

    async def _send(
        self, method: str, url: str, headers: Mapping[str, str], form: Mapping[str, str] | None
    ) -> Row:
        body = bytearray()
        check = _check if form is None else _check_token
        try:
            async with self._http.stream(method, url, headers=headers, data=form) as response:
                check(response.status_code, response.headers)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise DynamicsTooLargeError("The Dynamics 365 answer is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("The Dynamics 365 request failed.") from exc
        try:
            data = read_json(body)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("The Dynamics 365 answer is no JSON.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("The Dynamics 365 answer is not a record.")
        return data


@asynccontextmanager
async def dynamics_client(
    sign_in: SignIn,
    tokens: ScopedMemory[str],
    credential: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None = None,
) -> AsyncIterator[DynamicsClient]:
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield DynamicsClient(http, sign_in, tokens, credential)
