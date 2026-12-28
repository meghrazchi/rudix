"""Azure Blob Storage calls: GET requests to the one host of the SAS, with size limits."""

from __future__ import annotations

from collections.abc import Generator
from types import TracebackType
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.azure_blob_storage.errors import error_for
from app.domains.connectors.providers.azure_blob_storage.listing import (
    Listing,
    parse_blobs,
    parse_containers,
)
from app.domains.connectors.providers.azure_blob_storage.sas import Sas
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

MAX_RESULTS = 1000
# Without it Azure answers in the form of the year the SAS was made for: no folder entries, no
# archive tier.
API_VERSION = "2023-11-03"
_MAX_LIST_BYTES = 8 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024
_TIMEOUT = 30.0


class SasAuth(httpx.Auth):
    """Azure takes a SAS in the address only. It is added at the last moment, so that error
    tracking, which notes the address of a request when it is made, never sees it."""

    def __init__(self, sas: Sas) -> None:
        self._sas = sas

    def auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response, None]:
        query = f"{request.url.query.decode()}&{self._sas.query()}"
        request.url = request.url.copy_with(query=query.encode())
        yield request


class BlobClient:
    def __init__(self, sas: Sas, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._host = f"https://{sas.host}"
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT,
            transport=transport,
            follow_redirects=False,
            auth=SasAuth(sas),
            headers={"x-ms-version": API_VERSION},
        )

    async def __aenter__(self) -> BlobClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def list_blobs(
        self, container: str, *, prefix: str = "", limit: int = MAX_RESULTS, marker: str | None
    ) -> Listing:
        """Current files in the order of their names; no snapshots, versions, or deleted ones."""
        body = await self._list(
            f"/{container}", {"restype": "container"}, prefix=prefix, limit=limit, marker=marker
        )
        return parse_blobs(body, container=container, prefix=prefix)

    async def list_containers(
        self, *, prefix: str, limit: int, marker: str | None
    ) -> tuple[list[str], str | None]:
        return parse_containers(
            await self._list("/", {}, prefix=prefix, limit=limit, marker=marker)
        )

    async def read_blob(self, container: str, name: str, limit: int) -> bytes | None:
        """The current version of a file, or None when it is larger than ``limit``."""
        path = f"/{container}/{quote(name, safe='/')}"
        return await self._get(path, {}, limit=limit, reading_blob=True)

    async def _list(
        self, path: str, query: dict[str, str], *, prefix: str, limit: int, marker: str | None
    ) -> bytes:
        query = {**query, "comp": "list", "maxresults": str(min(max(limit, 1), MAX_RESULTS))}
        if prefix:
            query["prefix"] = prefix
        if marker:
            query["marker"] = marker
        body = await self._get(path, query, limit=_MAX_LIST_BYTES)
        if body is None:
            raise ConnectorProviderUnavailableError("Azure sent a list that is too large")
        return body

    async def _get(
        self, path: str, query: dict[str, str], *, limit: int, reading_blob: bool = False
    ) -> bytes | None:
        # A space as ``%20``: Azure does not document that it reads ``+`` as one.
        query = {**query, "api-version": API_VERSION}
        encoded = "&".join(f"{name}={quote(value, safe='')}" for name, value in query.items())
        address = f"{self._host}{path}?{encoded}"
        try:
            async with self._http.stream("GET", address) as response:
                if response.status_code == 200:
                    return await _read(response, limit)
                body = await _read(response, _MAX_ERROR_BYTES) or b""
        except httpx.HTTPError as exc:
            if reading_blob and isinstance(exc, httpx.DecodingError):
                # The file says it is compressed and is not.
                raise ConnectorContentError("The Azure file cannot be unpacked") from exc
            raise ConnectorProviderUnavailableError("Azure Blob Storage is unreachable") from exc
        raise error_for(response.status_code, response.headers, body, reading_blob=reading_blob)


async def _read(response: httpx.Response, limit: int) -> bytes | None:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > limit:
            return None
    return bytes(body)
