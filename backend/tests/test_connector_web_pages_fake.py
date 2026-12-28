"""A pretend website for the tests of the web pages connector. No network, no name service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.core import egress_guard
from app.domains.connectors.providers.web_pages.adapter import WebPagesAdapter

HOST = "www.example.test"
PUBLIC_IP = "93.184.216.34"
ORG, CONNECTION = str(uuid4()), str(uuid4())
Reply = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


def html(text: str, *, title: str = "Title", head: str = "", **headers: str) -> httpx.Response:
    body = f"<html><head><title>{title}</title>{head}</head><body>{text}</body></html>"
    return httpx.Response(
        200, content=body.encode(), headers={"content-type": "text/html; charset=utf-8", **headers}
    )


def forward(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": location})


def sitemap(*entries: str | tuple[str, str], index: bool = False) -> httpx.Response:
    outer, inner = ("sitemapindex", "sitemap") if index else ("urlset", "url")
    body = ""
    for entry in entries:
        path, changed = entry if isinstance(entry, tuple) else (entry, "")
        address = path if "://" in path else f"https://{HOST}{path}"
        lastmod = f"<lastmod>{changed}</lastmod>" if changed else ""
        body += f"<{inner}><loc>{address}</loc>{lastmod}</{inner}>"
    space = "http://www.sitemaps.org/schemas/sitemap/0.9"
    return httpx.Response(200, content=f'<{outer} xmlns="{space}">{body}</{outer}>'.encode())


class Website:
    def __init__(self, patch: pytest.MonkeyPatch) -> None:
        self.replies: dict[str, Reply] = {}
        self.requests: list[httpx.Request] = []
        self.addresses = [PUBLIC_IP]
        self.waited: list[float] = []

        async def resolve(host: str, port: int) -> list[str]:
            return list(self.addresses)

        async def sleep(seconds: float) -> None:
            self.waited.append(seconds)

        patch.setattr(egress_guard, "_resolver", resolve)
        patch.setattr(asyncio, "sleep", sleep)

    @property
    def asked(self) -> list[str]:
        return [request.url.raw_path.decode() for request in self.requests]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.get(request.url.raw_path.decode(), httpx.Response(404))
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            # A response object can be sent once.
            return httpx.Response(reply.status_code, headers=reply.headers, content=reply.content)
        return reply(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def adapter(self) -> WebPagesAdapter:
        return WebPagesAdapter(self.transport())


def credential(address: str = f"https://{HOST}/sitemap.xml", **settings: Any) -> dict[str, Any]:
    return {
        "service_account_json": {"address": address},
        "connection_scope": f"{ORG}:{CONNECTION}",
        **settings,
    }


async def full_page(
    adapter: WebPagesAdapter, cred: dict[str, Any], cursor: dict[str, Any], size: int = 100
) -> Any:
    return await adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=cred,
        cursor=cursor,
        page_size=size,
    )


async def delta_page(
    adapter: WebPagesAdapter, cred: dict[str, Any], cursor: dict[str, Any], size: int = 100
) -> Any:
    return await adapter.delta_sync(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=cred,
        cursor=cursor,
        page_size=size,
    )


async def full_pass(
    adapter: WebPagesAdapter, cred: dict[str, Any], size: int = 100
) -> tuple[list[Any], dict[str, Any]]:
    """All items, and the cursor the engine keeps: the one of the last request."""
    items: list[Any] = []
    cursor: dict[str, Any] = {}
    for _ in range(50):
        page = await full_page(adapter, cred, cursor, size)
        items += page.items
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor
    raise AssertionError("the full pass does not end")
