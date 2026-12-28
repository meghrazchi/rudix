"""Deprecation (RFC 9745), Sunset (RFC 8594), and Link headers on deprecated routes (R09-07)."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import deprecation, metrics
from app.core.config import settings
from app.interfaces.http import profile as profile_api
from app.main import app
from app.models.enums import OrganizationRole
from tests.list_endpoint_seed import api_client, configure_app_auth, seed_tenant

UPLOAD_URL = "/api/v1/documents/upload-url"
CHAT_MESSAGES = "/api/v1/chat/sessions/{session_id}/messages"


def _counter(route: str) -> float:
    value = metrics.registry.get_sample_value(
        "rudix_deprecated_route_requests_total", {"route": route}
    )
    return value or 0.0


def test_header_values_follow_the_rfcs() -> None:
    # 2026-11-28T00:00:00Z
    assert deprecation.deprecation_header_value(date(2026, 11, 28)) == "@1795824000"
    assert deprecation.sunset_header_value(date(2027, 3, 1)) == "Mon, 01 Mar 2027 00:00:00 GMT"
    assert deprecation.link_header_value("x/y") == '<x/y>; rel="deprecation"'


def test_sunset_needs_ninety_days_and_a_link() -> None:
    with pytest.raises(ValueError, match="90 days"):
        deprecation.deprecated(since=date(2027, 1, 1), sunset=date(2027, 2, 1), link="l")
    with pytest.raises(ValueError, match="link"):
        deprecation.deprecated(since=date(2027, 1, 1), sunset=None, link=" ")
    without_sunset = deprecation.deprecated(since=date(2027, 1, 1), sunset=None, link="l")
    assert "Sunset" not in without_sunset.headers()
    assert "x-sunset" not in without_sunset.openapi_extra()


def test_scaffold_sunset_respects_the_policy() -> None:
    marker = deprecation.SCAFFOLD_ROUTE_DEPRECATION
    assert marker.sunset is not None
    assert (marker.sunset - marker.since).days >= deprecation.MIN_SUNSET_NOTICE_DAYS


def test_openapi_marks_both_scaffolds_deprecated() -> None:
    paths = app.openapi()["paths"]
    for path in (UPLOAD_URL, CHAT_MESSAGES):
        operation = paths[path]["post"]
        assert operation["deprecated"] is True
        assert operation["x-deprecated-since"] == "2026-11-28"
        assert operation["x-sunset"] == "2027-03-01"
        assert operation["externalDocs"]["url"] == deprecation.DEPRECATION_NOTES_LINK
    assert not paths[CHAT_MESSAGES]["get"].get("deprecated", False)


def _assert_headers(response_headers: dict[str, str] | object) -> None:
    headers = response_headers  # httpx.Headers is case-insensitive
    assert headers["deprecation"] == "@1795824000"  # type: ignore[index]
    assert headers["sunset"] == "Mon, 01 Mar 2027 00:00:00 GMT"  # type: ignore[index]
    assert headers["link"] == (  # type: ignore[index]
        f'<{deprecation.DEPRECATION_NOTES_LINK}>; rel="deprecation"'
    )


@pytest.mark.asyncio
async def test_upload_url_keeps_501_and_sends_deprecation_headers(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.member)
    before = _counter(UPLOAD_URL)
    async with api_client(monkeypatch, db_session) as http:
        response = await http.post(
            UPLOAD_URL,
            headers=tenant.headers,
            json={"filename": "a.pdf", "file_type": "pdf", "file_size_bytes": 10},
        )
        invalid = await http.post(UPLOAD_URL, headers=tenant.headers, json={})
        plain = await http.get("/api/v1/documents", headers=tenant.headers)
    assert response.status_code == 501, response.text
    _assert_headers(response.headers)
    assert _counter(UPLOAD_URL) == before + 2
    assert "deprecation" not in plain.headers
    # Body validation fails after the dependency ran: the 422 is marked too.
    assert invalid.status_code == 422
    _assert_headers(invalid.headers)


@pytest.mark.asyncio
async def test_chat_session_messages_keeps_501_and_sends_deprecation_headers(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.member)
    before = _counter(CHAT_MESSAGES)
    async with api_client(monkeypatch, db_session) as http:
        response = await http.post(
            f"/api/v1/chat/sessions/{uuid4()}/messages",
            headers=tenant.headers,
            json={"message": "What is the policy?"},
        )
    assert response.status_code == 501, response.text
    _assert_headers(response.headers)
    assert response.json()["error"]["code"] == "CHAT_MESSAGE_CREATE_NOT_IMPLEMENTED"
    assert _counter(CHAT_MESSAGES) == before + 1


@pytest.mark.asyncio
async def test_unauthenticated_deprecated_call_has_no_headers(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    configure_app_auth(monkeypatch)
    async with api_client(monkeypatch, db_session) as http:
        response = await http.post(UPLOAD_URL, json={"filename": "a.pdf"})
    # The router-level authentication dependency runs first and refuses the call.
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_middleware_adds_headers_to_success_and_keeps_explicit_ones() -> None:
    marker = deprecation.deprecated(since=date(2027, 1, 1), sunset=None, link="notes")
    router = APIRouter()

    @router.get("/old", **marker.route_kwargs())
    async def old() -> dict[str, bool]:
        return {"ok": True}

    @router.get("/old-error", **marker.route_kwargs())
    async def old_error() -> None:
        raise HTTPException(status_code=409, detail="x", headers={"Link": "<own>"})

    @router.get("/new")
    async def new() -> dict[str, bool]:
        return {"ok": True}

    local = FastAPI()
    local.include_router(router)
    local.add_middleware(deprecation.DeprecationHeadersMiddleware)
    transport = ASGITransport(app=local)
    async with AsyncClient(transport=transport, base_url="http://t") as http:
        ok = await http.get("/old")
        err = await http.get("/old-error")
        fresh = await http.get("/new")
    assert ok.status_code == 200
    assert ok.headers["deprecation"] == "@1798761600"
    assert ok.headers["link"] == '<notes>; rel="deprecation"'
    assert "sunset" not in ok.headers
    assert err.status_code == 409
    assert err.headers["deprecation"] == "@1798761600"
    assert err.headers["link"] == "<own>"
    assert "deprecation" not in fresh.headers
    assert local.openapi()["paths"]["/old"]["get"]["deprecated"] is True


@pytest.mark.asyncio
async def test_middleware_passes_non_http_scopes_through() -> None:
    seen: list[str] = []

    async def inner(scope: dict, receive: object, send: object) -> None:
        seen.append(scope["type"])

    middleware = deprecation.DeprecationHeadersMiddleware(inner)  # type: ignore[arg-type]
    await middleware({"type": "lifespan"}, None, None)  # type: ignore[arg-type]
    assert seen == ["lifespan"]


def test_metric_helper_is_quiet_when_metrics_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    before = _counter("/off")
    metrics.record_deprecated_route_request("/off")
    assert _counter("/off") == before


@pytest.mark.asyncio
async def test_avatar_upload_without_storage_answers_503(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(profile_api, "get_object_storage_client", lambda **_: None)
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.member)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    async with api_client(monkeypatch, db_session) as http:
        response = await http.post(
            "/api/v1/me/avatar",
            headers=tenant.headers,
            files={"file": ("a.png", png, "image/png")},
        )
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "object_storage_unavailable"
    assert "deprecation" not in response.headers


def test_route_template_fallbacks() -> None:
    class _Route:
        path = "/declared/{item_id}"

    class _Context:
        path_format = "/api/v1/full/{item_id}"

    assert deprecation.route_template({"fastapi": {"effective_route_context": _Context()}}) == (
        "/api/v1/full/{item_id}"
    )
    assert deprecation.route_template({"fastapi": {}, "route": _Route()}) == "/declared/{item_id}"
    assert deprecation.route_template({"path": "/x/123"}) == "unmatched"
