"""S3 calls: signed GET requests to one regional endpoint, with size limits."""

from __future__ import annotations

from datetime import UTC, datetime
from types import TracebackType

import httpx

from app.domains.connectors.providers.amazon_s3.config import S3Config
from app.domains.connectors.providers.amazon_s3.errors import error_for
from app.domains.connectors.providers.amazon_s3.listing import Listing, parse_listing
from app.domains.connectors.providers.amazon_s3.signing import (
    encode_path,
    encode_query,
    signed_headers,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

MAX_KEYS = 1000
# 1000 names of 1024 bytes, each byte sent as ``%XX``, and their other fields.
_MAX_LIST_BYTES = 8 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024
_TIMEOUT = 30.0


class S3Client:
    def __init__(self, config: S3Config, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._config = config
        # A redirect is never followed: the signature is for this host only.
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False
        )

    async def __aenter__(self) -> S3Client:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def list_objects(self, token: str | None, limit: int) -> Listing:
        config = self._config
        query = {
            "list-type": "2",
            "encoding-type": "url",
            "max-keys": str(min(max(limit, 1), MAX_KEYS)),
        }
        if config.prefix:
            query["prefix"] = config.prefix
        if token:
            query["continuation-token"] = token
        body = await self._get(config.base_path or "/", query, limit=_MAX_LIST_BYTES)
        if body is None:
            raise ConnectorProviderUnavailableError("Amazon S3 sent a list that is too large")
        return parse_listing(body, bucket=config.bucket, prefix=config.prefix)

    async def read_object(self, key: str, limit: int) -> bytes | None:
        """The current version of an object, or None when it is larger than ``limit``."""
        path = f"{self._config.base_path}/{key}"
        return await self._get(path, {}, limit=limit, reading_object=True)

    def _request(self, path: str, query: dict[str, str]) -> httpx.Request:
        config = self._config
        encoded_path, encoded_query = encode_path(path), encode_query(query)
        headers = signed_headers(
            host=config.host,
            encoded_path=encoded_path,
            encoded_query=encoded_query,
            region=config.region,
            access_key_id=config.access_key_id,
            secret_access_key=config.secret_access_key,
            now=datetime.now(UTC),
        )
        address = f"https://{config.host}{encoded_path}"
        if encoded_query:
            address = f"{address}?{encoded_query}"
        return self._http.build_request("GET", address, headers=headers)

    async def _get(
        self, path: str, query: dict[str, str], *, limit: int, reading_object: bool = False
    ) -> bytes | None:
        try:
            response = await self._http.send(self._request(path, query), stream=True)
            try:
                if response.status_code == 200:
                    return await _read(response, limit)
                body = await _read(response, _MAX_ERROR_BYTES) or b""
            finally:
                await response.aclose()
        except httpx.HTTPError as exc:
            if reading_object and isinstance(exc, httpx.DecodingError):
                # The object says it is compressed and is not.
                raise ConnectorContentError("The Amazon S3 file cannot be unpacked") from exc
            raise ConnectorProviderUnavailableError("Amazon S3 is unreachable") from exc
        raise error_for(response.status_code, response.headers, body, reading_object=reading_object)


async def _read(response: httpx.Response, limit: int) -> bytes | None:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > limit:
            return None
    return bytes(body)
