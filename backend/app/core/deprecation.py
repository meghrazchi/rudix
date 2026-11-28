"""Deprecation and Sunset headers for deprecated API routes (R09-07).

``deprecated(since=..., sunset=..., link=...)`` returns a :class:`RouteDeprecation`. Spread
``route_kwargs()`` into the route decorator: it marks the operation ``deprecated`` in OpenAPI
(with ``x-deprecated-since`` and ``x-sunset``) and adds a dependency that, on every request:

- sets ``Deprecation: @<unix seconds>`` (RFC 9745) and, when a sunset date is known,
  ``Sunset: <IMF-fixdate>`` (RFC 8594), plus ``Link: <link>; rel="deprecation"``;
- counts the request in ``rudix_deprecated_route_requests_total{route}`` (route template).

The headers are stored in the request scope and added by :class:`DeprecationHeadersMiddleware`
to whatever response leaves the app, so error responses (a deprecated scaffold that answers
501, a 403, a 422 after the dependency ran) carry them too. The policy is in docs/29.
"""

from __future__ import annotations

from calendar import timegm
from dataclasses import dataclass
from datetime import date
from email.utils import formatdate
from typing import Any

from fastapi import Depends, Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.metrics import record_deprecated_route_request

SCOPE_STATE_KEY = "rudix_deprecation_headers"
MIN_SUNSET_NOTICE_DAYS = 90
# Where the notices live (docs/29, section "Deprecated routes"); a relative reference so no
# deployment host is hard-coded.
DEPRECATION_NOTES_LINK = "docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md#deprecated-routes"
# 0.9.0 announcement; Sunset at least MIN_SUNSET_NOTICE_DAYS later. 1.0.0 keeps both
# scaffolds until this Sunset; removal in the first release after it (1.1.0, docs/29).
SCAFFOLD_ROUTES_DEPRECATED_SINCE = date(2026, 11, 28)
SCAFFOLD_ROUTES_SUNSET = date(2027, 3, 1)


def _unix_seconds(day: date) -> int:
    return int(timegm(day.timetuple()))


def deprecation_header_value(since: date) -> str:
    """RFC 9745 ``Deprecation`` structured-field date: ``@<unix seconds>``."""
    return f"@{_unix_seconds(since)}"


def sunset_header_value(sunset: date) -> str:
    """RFC 8594 ``Sunset`` HTTP-date (IMF-fixdate, GMT)."""
    return formatdate(_unix_seconds(sunset), usegmt=True)


def link_header_value(link: str) -> str:
    return f'<{link}>; rel="deprecation"'


def route_template(scope: Scope) -> str:
    """Full route template of the matched route (``/api/v1/chat/sessions/{session_id}/...``).

    FastAPI 0.165 keeps the template of an included route, prefixes and all, in its effective
    route context; ``scope["route"]`` only has the path of the router that declared it. Never
    the raw URL path, so ids never become label values.
    """
    fastapi_scope = scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        template = getattr(fastapi_scope.get("effective_route_context"), "path_format", None)
        if isinstance(template, str) and template:
            return template
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) and path else "unmatched"


@dataclass(frozen=True)
class RouteDeprecation:
    since: date
    sunset: date | None
    link: str

    def __post_init__(self) -> None:
        if not self.link.strip():
            raise ValueError("a deprecated route needs a link to its migration notes")
        if self.sunset is not None and (self.sunset - self.since).days < MIN_SUNSET_NOTICE_DAYS:
            raise ValueError(
                f"Sunset must be at least {MIN_SUNSET_NOTICE_DAYS} days after the announcement"
            )

    def headers(self) -> dict[str, str]:
        values = {
            "Deprecation": deprecation_header_value(self.since),
            "Link": link_header_value(self.link),
        }
        if self.sunset is not None:
            values["Sunset"] = sunset_header_value(self.sunset)
        return values

    def openapi_extra(self) -> dict[str, Any]:
        extra: dict[str, Any] = {"x-deprecated-since": self.since.isoformat()}
        if self.sunset is not None:
            extra["x-sunset"] = self.sunset.isoformat()
        extra["externalDocs"] = {"description": "Deprecation notice", "url": self.link}
        return extra

    async def __call__(self, request: Request) -> None:
        request.scope.setdefault("state", {})[SCOPE_STATE_KEY] = self.headers()
        record_deprecated_route_request(route_template(request.scope))

    def route_kwargs(self) -> dict[str, Any]:
        """Keyword arguments for ``@router.<method>(...)``."""
        return {
            "deprecated": True,
            "dependencies": [Depends(self)],
            "openapi_extra": self.openapi_extra(),
        }


def deprecated(*, since: date, sunset: date | None, link: str) -> RouteDeprecation:
    """Describe a deprecated route; see the module docstring."""
    return RouteDeprecation(since=since, sunset=sunset, link=link)


# The two 0.x scaffolds that answer 501 (R09-07): kept, now deprecated.
SCAFFOLD_ROUTE_DEPRECATION = deprecated(
    since=SCAFFOLD_ROUTES_DEPRECATED_SINCE,
    sunset=SCAFFOLD_ROUTES_SUNSET,
    link=DEPRECATION_NOTES_LINK,
)


class DeprecationHeadersMiddleware:
    """Adds the headers a :class:`RouteDeprecation` dependency stored in the scope."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # Created here so copies of the scope made further in share the same dict.
        scope.setdefault("state", {})

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                state = scope.get("state") or {}
                stored = state.get(SCOPE_STATE_KEY) if isinstance(state, dict) else None
                if stored:
                    present = {name.lower() for name, _ in message.get("headers", [])}
                    extra = [
                        (name.lower().encode("latin-1"), value.encode("latin-1"))
                        for name, value in stored.items()
                        if name.lower().encode("latin-1") not in present
                    ]
                    message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        await self.app(scope, receive, send_with_headers)
