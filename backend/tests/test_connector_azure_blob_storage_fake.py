"""Answers of Azure Blob Storage and calls of the connector, for its tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4
from xml.sax.saxutils import escape

import httpx

from app.domains.connectors.providers.azure_blob_storage.adapter import AzureBlobStorageAdapter
from app.domains.connectors.providers.azure_blob_storage.normalizer import item_id
from app.domains.connectors.services.provider_adapter import (
    DeltaPage,
    ItemPage,
    SourcePage,
)

HOST = "exampleaccount.blob.core.windows.net"
SIGNATURE = "placeholder/not+a/real+signature="
ORG, CONNECTION = str(uuid4()), str(uuid4())
LATER = (datetime.now(UTC) + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
Handler = Callable[[httpx.Request], httpx.Response]

CONTAINER_SAS = {"sp": "rl", "se": LATER, "spr": "https", "sv": "2022-11-02", "sr": "c"}
ACCOUNT_SAS = {"sv": "2022-11-02", "ss": "b", "srt": "sco", "sp": "rl", "se": LATER}


def sas_url(container: str = "", *, host: str = HOST, **changes: str | None) -> str:
    """A container SAS when there is a container, else one for the account."""
    values = {**(CONTAINER_SAS if container else ACCOUNT_SAS), "sig": SIGNATURE, **changes}
    query = urlencode({name: value for name, value in values.items() if value is not None})
    return f"https://{host}/{container}?{query}"


def credential(url: str | None = None, **settings: Any) -> dict[str, Any]:
    return {
        "service_account_json": {"sas_url": url or sas_url()},
        "connection_scope": f"{ORG}:{CONNECTION}",
        "containers": ["docs"],
        **settings,
    }


def entry(name: str, *, outside: str = "", **fields: Any) -> str:
    values = {
        "Last-Modified": "Sun, 01 Mar 2026 10:00:00 GMT",
        "Etag": "0x8DC1",
        "Content-Length": 10,
        "AccessTier": "Hot",
        **{key.replace("_", "-"): value for key, value in fields.items()},
    }
    inner = "".join(f"<{key}>{value}</{key}>" for key, value in values.items())
    return f"<Blob><Name>{escape(name)}</Name>{outside}<Properties>{inner}</Properties></Blob>"


def listing(
    *entries: str, marker: str = "", container: str = "docs", prefix: str = ""
) -> httpx.Response:
    body = (
        '\ufeff<?xml version="1.0" encoding="utf-8"?>'
        f'<EnumerationResults ServiceEndpoint="https://{HOST}/" ContainerName="{container}">'
        f"<Prefix>{prefix}</Prefix><Blobs>{''.join(entries)}</Blobs>"
        f"<NextMarker>{marker}</NextMarker></EnumerationResults>"
    )
    return httpx.Response(200, content=body.encode())


def containers(*names: str, marker: str = "") -> httpx.Response:
    rows = "".join(f"<Container><Name>{name}</Name></Container>" for name in names)
    body = (
        f"<EnumerationResults><Containers>{rows}</Containers>"
        f"<NextMarker>{marker}</NextMarker></EnumerationResults>"
    )
    return httpx.Response(200, content=body.encode())


def error(status: int, code: str = "", headers: dict[str, str] | None = None) -> httpx.Response:
    body = f"<Error><Code>{code}</Code><Message>private</Message></Error>" if code else ""
    return httpx.Response(status, content=body.encode(), headers=headers)


def adapter(handler: Handler) -> AzureBlobStorageAdapter:
    return AzureBlobStorageAdapter(httpx.MockTransport(handler))


async def full(handler: Handler, given: dict[str, Any] | None = None, **values: Any) -> ItemPage:
    arguments: dict[str, Any] = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": given or credential(),
        "cursor": {},
        "page_size": 100,
        **values,
    }
    return await adapter(handler).list_items(**arguments)


async def delta(handler: Handler, cursor: dict[str, Any], given: dict[str, Any]) -> DeltaPage:
    return await adapter(handler).delta_sync(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=given,
        cursor=cursor,
        page_size=100,
    )


async def download(
    handler: Handler, path: str = "a.txt", url: str | None = None, **settings: Any
) -> tuple[bytes, str, str] | None:
    return await adapter(handler).download_file_content(
        provider_item_id=item_id("docs", path),
        mime_type=None,
        decrypted_credential=credential(url, **settings),
        metadata={"path": path},
    )


async def discover(handler: Handler, url: str | None = None, **values: Any) -> SourcePage:
    return await adapter(handler).discover_sources(decrypted_credential=credential(url), **values)


def no_request(request: httpx.Request) -> httpx.Response:
    raise AssertionError("no request expected")
