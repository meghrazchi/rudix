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

``deprecated_query_alias(old=..., new=..., since=...)`` (1.0.0, R10-01) does the same for a
renamed query parameter: see :class:`QueryParameterAlias`.
"""

from __future__ import annotations

import inspect
from calendar import timegm
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from email.utils import formatdate
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.metrics import record_deprecated_parameter_request, record_deprecated_route_request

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


# 1.0.0 (R10-01): ``search`` is the canonical search parameter; old names stay as aliases
# for all of /api/v1 (no Sunset; removal only in /api/v2). docs/29 "Deprecated parameters".
DEPRECATED_PARAMETERS_LINK = "docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md#deprecated-parameters"
SEARCH_ALIASES_DEPRECATED_SINCE = date(2026, 11, 28)
CONFLICTING_PARAMETERS_ERROR = "conflicting_parameters"


@dataclass(frozen=True)
class QueryParameterAlias:
    """A query parameter ``old`` that is a deprecated alias of ``new``.

    :meth:`dependency` returns a FastAPI dependency that declares both parameters (``old``
    marked ``deprecated`` in OpenAPI, same ``max_length``) and resolves the value:

    - only ``new`` (or neither): its value, no headers;
    - ``old``: its value; the response carries ``Deprecation`` and ``Link`` (no ``Sunset``)
      and ``rudix_deprecated_parameter_requests_total{route,parameter}`` counts it;
    - both with different values: ``422 VALIDATION_ERROR`` with a ``details`` item of type
      ``conflicting_parameters`` (the headers are sent too). Equal values are accepted.
    """

    old: str
    new: str
    since: date
    max_length: int | None = None
    link: str = DEPRECATED_PARAMETERS_LINK

    def __post_init__(self) -> None:
        if not self.old.isidentifier() or not self.new.isidentifier() or self.old == self.new:
            raise ValueError("aliases need two different identifier parameter names")
        if not self.link.strip():
            raise ValueError("a deprecated parameter needs a link to its migration notes")

    def headers(self) -> dict[str, str]:
        return {
            "Deprecation": deprecation_header_value(self.since),
            "Link": link_header_value(self.link),
        }

    def resolve(self, request: Request, new_value: str | None, old_value: str | None) -> str | None:
        if old_value is None:
            return new_value
        request.scope.setdefault("state", {})[SCOPE_STATE_KEY] = self.headers()
        record_deprecated_parameter_request(route_template(request.scope), self.old)
        if new_value is not None and new_value != old_value:
            raise RequestValidationError(
                [
                    {
                        "type": CONFLICTING_PARAMETERS_ERROR,
                        "loc": ("query", self.old),
                        "msg": f"'{self.old}' is a deprecated alias of '{self.new}'; "
                        "send only one of them",
                        "input": None,
                    }
                ]
            )
        return old_value

    def dependency(self) -> Callable[..., Awaitable[str | None]]:
        alias = self

        async def resolve_alias(request: Request, **values: str | None) -> str | None:
            return alias.resolve(request, values.get(alias.new), values.get(alias.old))

        keyword = inspect.Parameter.KEYWORD_ONLY
        resolve_alias.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [
                inspect.Parameter("request", keyword, annotation=Request),
                inspect.Parameter(
                    self.new,
                    keyword,
                    default=None,
                    annotation=Annotated[str | None, Query(max_length=self.max_length)],
                ),
                inspect.Parameter(
                    self.old,
                    keyword,
                    default=None,
                    annotation=Annotated[
                        str | None,
                        Query(
                            max_length=self.max_length,
                            deprecated=True,
                            description=f"Deprecated alias of `{self.new}` (since "
                            f"{self.since.isoformat()}); removal only in /api/v2.",
                        ),
                    ],
                ),
            ],
            return_annotation=str | None,
        )
        return resolve_alias


def deprecated_query_alias(
    *, old: str, new: str, since: date, max_length: int | None = None
) -> QueryParameterAlias:
    """Describe a deprecated query-parameter alias; see :class:`QueryParameterAlias`."""
    return QueryParameterAlias(old=old, new=new, since=since, max_length=max_length)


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
