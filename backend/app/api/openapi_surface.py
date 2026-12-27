"""Audience of every HTTP and WebSocket route (R09-07, contract 7).

Each route is ``public`` (documented in ``docs/api/openapi.public.json`` and covered by the
deprecation policy in docs/29), ``internal`` (used by the Rudix web app, bots, webhooks, or
operators; may change without notice), or ``admin`` (organisation administration).

Resolution order for a route ``(method, path)``:

1. ``AUDIENCE_BY_ROUTE`` (paths relative to the API prefix) or ``ROOT_ROUTE_AUDIENCE``
   (paths outside the API prefix);
2. every path under ``/admin`` is ``admin``;
3. ``AUDIENCE_BY_TAG`` for the route's first tag.

A route none of these classify is unclassified, and ``tests/test_openapi_surface.py`` fails.
``public`` is granted only by an explicit ``AUDIENCE_BY_ROUTE`` entry, never by a tag, so a
new route in a public router is internal until someone decides otherwise. A package merged
later adds its routes here.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Literal, cast

Audience = Literal["public", "internal", "admin"]
AUDIENCES: tuple[Audience, ...] = ("public", "internal", "admin")

ADMIN_PATH_PREFIX = "/admin"
WEBSOCKET_METHOD = "WEBSOCKET"

# Tag defaults. ``public`` is deliberately not allowed here (see the module docstring).
AUDIENCE_BY_TAG: dict[str, Audience] = {
    "ab-experiments": "admin",
    "admin-status": "internal",
    "agent": "internal",
    "agent-workflows": "internal",
    # 1.9.0 (AI Protect): issues, policies, and settings of the security team.
    "ai-security": "admin",
    "analytics": "internal",
    "auth": "internal",
    "auth-account": "internal",
    # 0.9.0 (A2, R09-02): MFA enrolment, challenge, and step-up; used by the web app.
    "auth-mfa": "internal",
    "automations": "internal",
    "billing": "internal",
    "bots": "internal",
    "chat": "internal",
    "collections": "internal",
    "connector-discovery": "internal",
    "connectors": "internal",
    # 1.9.0 (AI Protect, R19-01): scope labels.
    "data-scopes": "admin",
    # 1.4.0 (R14-08): document relations, path, and neighbourhood reads; used by the web app.
    "document-relations": "internal",
    "documents": "internal",
    "evaluation-sets": "admin",
    "evaluations": "admin",
    "events": "internal",
    "feature-flags": "internal",
    "feedback-review": "admin",
    "graph-explorer": "internal",
    "health": "internal",
    "memory": "internal",
    "metadata": "internal",
    "metrics": "internal",
    "model-credentials": "admin",
    "model-profiles": "admin",
    "model-provider-settings": "admin",
    "notifications": "internal",
    "organization": "internal",
    "pipeline": "internal",
    "profile": "internal",
    "prompt-templates": "admin",
    "public-contact": "internal",
    "public-status": "internal",
    "quality-gates": "admin",
    "quotas": "internal",
    "rag-profiles": "admin",
    "reports": "internal",
    "safety-evals": "admin",
    "scim": "internal",
    "security": "internal",
    "team": "internal",
    "telemetry": "internal",
    "verified-answers": "internal",
}

# Explicit per-route audience, paths relative to the API prefix. Every ``public`` route is
# listed here; ``internal`` entries document routes whose tag would be misleading.
AUDIENCE_BY_ROUTE: dict[tuple[str, str], Audience] = {
    # Health and status.
    ("GET", "/health"): "public",
    ("GET", "/ready"): "public",
    ("GET", "/status"): "public",
    # Documents.
    ("POST", "/documents/upload"): "public",
    ("GET", "/documents"): "public",
    ("GET", "/documents/{document_id}"): "public",
    ("GET", "/documents/{document_id}/status"): "public",
    ("DELETE", "/documents/{document_id}"): "public",
    # Deprecated scaffold (501); kept out of the public document.
    ("POST", "/documents/upload-url"): "internal",
    # Collections.
    ("GET", "/collections"): "public",
    ("POST", "/collections"): "public",
    ("GET", "/collections/{collection_id}"): "public",
    ("PATCH", "/collections/{collection_id}"): "public",
    ("DELETE", "/collections/{collection_id}"): "public",
    ("GET", "/collections/{collection_id}/documents"): "public",
    ("POST", "/collections/{collection_id}/documents"): "public",
    ("DELETE", "/collections/{collection_id}/documents/{document_id}"): "public",
    # Chat.
    ("POST", "/chat"): "public",
    ("POST", "/chat/sessions"): "public",
    ("GET", "/chat/sessions"): "public",
    ("GET", "/chat/sessions/{session_id}"): "public",
    ("GET", "/chat/sessions/{session_id}/messages"): "public",
    # Deprecated scaffold (501); kept out of the public document.
    ("POST", "/chat/sessions/{session_id}/messages"): "internal",
    # Browser-only: WebSocket tickets and the chat socket itself.
    ("POST", "/chat/ws-ticket"): "internal",
    (WEBSOCKET_METHOD, "/chat/ws"): "internal",
}

# Routes outside the API prefix (framework docs, the root metrics endpoint).
ROOT_ROUTE_AUDIENCE: dict[tuple[str, str], Audience] = {
    ("GET", "/openapi.json"): "internal",
    ("GET", "/docs"): "internal",
    ("GET", "/docs/oauth2-redirect"): "internal",
    ("GET", "/redoc"): "internal",
    ("GET", "/metrics"): "internal",
}


@dataclass(frozen=True)
class RouteInfo:
    """One method of one route, as the classification sees it."""

    method: str
    path: str
    tags: tuple[str, ...]
    # 1.0.0 (R10-01): the route is marked ``deprecated`` (docs/api/ROUTE_INDEX.md).
    deprecated: bool = False


def _normalise_method(method: str) -> str:
    upper = method.upper()
    # Starlette adds HEAD to every GET route; it shares the GET audience.
    return "GET" if upper == "HEAD" else upper


def relative_path(path: str, api_prefix: str) -> str | None:
    """Return ``path`` relative to ``api_prefix``, or None when it is outside the prefix."""
    prefix = api_prefix.rstrip("/")
    if not prefix:
        return path
    if path == prefix:
        return "/"
    if path.startswith(prefix + "/"):
        return path[len(prefix) :]
    return None


def classify(method: str, path: str, tags: Sequence[str], *, api_prefix: str) -> Audience | None:
    """Return the audience of one route method, or None when it is unclassified."""
    normalised = _normalise_method(method)
    relative = relative_path(path, api_prefix)
    if relative is None:
        return ROOT_ROUTE_AUDIENCE.get((normalised, path))
    explicit = AUDIENCE_BY_ROUTE.get((normalised, relative))
    if explicit is not None:
        return explicit
    if relative == ADMIN_PATH_PREFIX or relative.startswith(ADMIN_PATH_PREFIX + "/"):
        return "admin"
    for tag in tags:
        tagged = AUDIENCE_BY_TAG.get(tag)
        if tagged is not None:
            return tagged
    return None


def iter_routes(routes: Iterable[object]) -> Iterator[RouteInfo]:
    """Yield every method of every route in an app's route table, included routers too."""
    from fastapi.routing import iter_route_contexts

    for route in iter_route_contexts(list(routes)):  # type: ignore[arg-type]
        path = route.path
        if not isinstance(path, str):
            continue
        methods = route.methods
        tags = tuple(str(tag) for tag in (getattr(route, "tags", None) or ()))
        deprecated = bool(getattr(route, "deprecated", False))
        if not methods:
            yield RouteInfo(method=WEBSOCKET_METHOD, path=path, tags=tags, deprecated=deprecated)
            continue
        for method in sorted(cast(set[str], methods)):
            yield RouteInfo(method=method, path=path, tags=tags, deprecated=deprecated)


def public_operations(routes: Iterable[object], *, api_prefix: str) -> set[tuple[str, str]]:
    """Return ``(lower-case method, full path)`` of every public operation."""
    public: set[tuple[str, str]] = set()
    for info in iter_routes(routes):
        if info.method in {"HEAD", WEBSOCKET_METHOD}:
            continue
        audience = classify(info.method, info.path, info.tags, api_prefix=api_prefix)
        if audience == "public":
            public.add((info.method.lower(), info.path))
    return public
