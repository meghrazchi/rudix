"""Every route has an audience; no admin route is public (R09-07, contract 7)."""

from __future__ import annotations

from app.api import openapi_surface as surface
from app.core.config import settings
from app.main import app


def _classified() -> list[tuple[surface.RouteInfo, surface.Audience | None]]:
    return [
        (info, surface.classify(info.method, info.path, info.tags, api_prefix=settings.api_prefix))
        for info in surface.iter_routes(app.routes)
    ]


def test_every_route_is_classified() -> None:
    unclassified = sorted(
        f"{info.method} {info.path} tags={list(info.tags)}"
        for info, audience in _classified()
        if audience is None
    )
    assert unclassified == [], "Classify these routes in app/api/openapi_surface.py: " + "; ".join(
        unclassified
    )


def test_route_table_is_not_empty() -> None:
    infos = list(surface.iter_routes(app.routes))
    assert len(infos) > 300
    assert any(info.method == surface.WEBSOCKET_METHOD for info in infos)


def test_no_admin_path_is_public() -> None:
    prefix = settings.api_prefix.rstrip("/") + surface.ADMIN_PATH_PREFIX
    public_admin = [
        f"{info.method} {info.path}"
        for info, audience in _classified()
        if audience == "public" and info.path.startswith(prefix)
    ]
    assert public_admin == []


def test_admin_prefix_routes_are_admin_unless_overridden() -> None:
    prefix = settings.api_prefix.rstrip("/") + surface.ADMIN_PATH_PREFIX + "/"
    admin_routes = [(info, aud) for info, aud in _classified() if info.path.startswith(prefix)]
    assert admin_routes
    assert {aud for _, aud in admin_routes} == {"admin"}


def test_tag_defaults_never_grant_public() -> None:
    assert "public" not in set(surface.AUDIENCE_BY_TAG.values())


def test_every_explicit_route_exists() -> None:
    live = {
        (surface._normalise_method(info.method), info.path)
        for info in surface.iter_routes(app.routes)
    }
    prefix = settings.api_prefix.rstrip("/")
    stale = [
        f"{method} {path}"
        for (method, path) in surface.AUDIENCE_BY_ROUTE
        if (method, prefix + path) not in live
    ]
    stale += [f"{m} {p}" for (m, p) in surface.ROOT_ROUTE_AUDIENCE if (m, p) not in live]
    assert stale == []


def test_initial_public_set() -> None:
    public = surface.public_operations(app.routes, api_prefix=settings.api_prefix)
    prefix = settings.api_prefix.rstrip("/")
    expected = {
        ("get", "/health"),
        ("get", "/ready"),
        ("get", "/status"),
        ("post", "/documents/upload"),
        ("get", "/documents"),
        ("get", "/documents/{document_id}"),
        ("get", "/documents/{document_id}/status"),
        ("delete", "/documents/{document_id}"),
        ("post", "/chat"),
        ("get", "/chat/sessions"),
        ("get", "/chat/sessions/{session_id}/messages"),
        ("get", "/collections"),
    }
    assert {(m, prefix + p) for m, p in expected} <= public
    internal = {
        ("post", "/auth/login"),
        ("post", "/auth/token/refresh"),
        ("post", "/telemetry/web-vitals"),
        ("post", "/chat/ws-ticket"),
        ("get", "/metrics"),
        ("post", "/bots/slack/events"),
        ("get", "/scim/v2/Users"),
        ("post", "/documents/upload-url"),
        ("post", "/chat/sessions/{session_id}/messages"),
    }
    assert not ({(m, prefix + p) for m, p in internal} & public)


def test_classify_rules() -> None:
    assert surface.classify("GET", "/api/v1/admin/anything", (), api_prefix="/api/v1") == "admin"
    assert surface.classify("HEAD", "/api/v1/health", ("health",), api_prefix="/api/v1") == (
        "public"
    )
    assert surface.classify("GET", "/api/v1/new", ("unknown-tag",), api_prefix="/api/v1") is None
    assert surface.classify("GET", "/elsewhere", (), api_prefix="/api/v1") is None
    assert surface.classify("GET", "/api/v1/x", ("documents",), api_prefix="/api/v1") == (
        "internal"
    )
    assert surface.relative_path("/api/v1", "/api/v1") == "/"
    assert surface.relative_path("/x/y", "") == "/x/y"
    assert surface.relative_path("/api/v10/x", "/api/v1") is None
