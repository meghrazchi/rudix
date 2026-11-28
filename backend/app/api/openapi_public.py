"""Build the public OpenAPI document from the app schema (R09-07).

``build_public_schema`` keeps only the operations ``app/api/openapi_surface.py`` marks
``public``, prunes component schemas nothing references any more, and adds what an
integrator needs that the app schema does not carry: the description (authentication,
pagination, errors, rate limits), security schemes for API keys and service-account
tokens, a server template, the error envelope, and the common error responses. The result is
committed as ``docs/api/openapi.public.json`` (``scripts/export_openapi.py --public``).
"""

from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import Any

PUBLIC_TITLE = "Rudix Public API"
HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_REF_PREFIX = "#/components/schemas/"

PUBLIC_DESCRIPTION = """\
Upload documents, organise them in collections, and ask grounded questions with citations.
The full guide, quickstart, and deprecation policy are in
`docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md`.

## Authentication

Send `Authorization: Bearer <token>` with either an **API key** (`rudix_...`, created under
Admin -> API keys, limited to its scopes) or a
**service-account token** (`svc_...`). Both are bound to one organisation, so no
organisation header is needed. Keys are shown once; store them as secrets.

Scopes: `documents:read` (list and read documents), `documents:write` (also upload and
delete), `collections:read` (list and read collections and their documents),
`collections:write` (also create, update, delete, and change membership), `chat:write`
(ask questions, list chat sessions and messages).

An API key acts for the member who created it. Service-account tokens can read documents,
their status, and collections; upload, delete, collection changes, and chat need an API key
(`403 CREDENTIAL_NOT_LINKED_TO_USER`).

Search: `search` is the search parameter of every list that has one; `filename_query` and
`name_query` are deprecated aliases (they send `Deprecation` and `Link` headers).

## Pagination

List endpoints take `limit` and either `offset` or `cursor`. A response with `next_cursor`
has more items; pass it back as `cursor`. With a cursor, `total` may be `null` unless
`include_total=true`.

## Errors

Every error has the same body: `{"error": {"code", "message", "request_id", "details"},
"detail"}`. `code` is stable and machine-readable (see docs/29 for the list); `request_id`
is also returned in the `X-Request-ID` header. `detail` is a legacy alias.

## Rate limits

A limited request answers `429` with `Retry-After` (seconds), `X-RateLimit-Limit`,
`X-RateLimit-Remaining`, `X-RateLimit-Reset` (Unix seconds), and sometimes
`X-RateLimit-Scope`. Retry after the indicated delay.

## Versioning

`/api/v1` changes only additively. Deprecated operations are marked `deprecated` and send
`Deprecation`, `Sunset`, and `Link` headers at least 90 days before removal.
"""

SECURITY_SCHEMES: dict[str, Any] = {
    "ApiKey": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "rudix_...",
        "description": "Organisation API key with scopes (Admin -> API keys).",
    },
    "ServiceAccountToken": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "svc_...",
        "description": (
            "Service-account token for a non-human integration (document and collection "
            "reads only)."
        ),
    },
}

SERVERS: list[dict[str, Any]] = [
    {
        "url": "https://{host}",
        "description": "Your Rudix deployment",
        "variables": {"host": {"default": "rudix.example.com"}},
    }
]

ERROR_ENVELOPE_SCHEMA: dict[str, Any] = {
    "title": "ErrorEnvelope",
    "type": "object",
    "required": ["error"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message", "request_id"],
            "properties": {
                "code": {"type": "string", "examples": ["DOCUMENT_NOT_FOUND"]},
                "message": {"type": "string"},
                "request_id": {"type": "string"},
                "details": {"description": "Structured details, or null."},
            },
        },
        "detail": {
            "description": (
                "Legacy alias of the original error detail. Deprecated: kept for all of "
                "/api/v1, removed only in /api/v2; read error.code and error.details instead."
            ),
            "deprecated": True,
        },
    },
}

_RATE_LIMIT_HEADERS: dict[str, Any] = {
    "Retry-After": {"schema": {"type": "integer"}, "description": "Seconds to wait."},
    "X-RateLimit-Limit": {"schema": {"type": "integer"}},
    "X-RateLimit-Remaining": {"schema": {"type": "integer"}},
    "X-RateLimit-Reset": {"schema": {"type": "integer"}, "description": "Unix seconds."},
}

COMMON_RESPONSES: dict[str, dict[str, Any]] = {
    "Unauthenticated": {"description": "Missing, invalid, revoked, or expired credentials."},
    "Forbidden": {"description": "The credential lacks the scope or role for this operation."},
    "NotFound": {"description": "The resource does not exist or is not visible to you."},
    "RateLimited": {"description": "Too many requests.", "headers": _RATE_LIMIT_HEADERS},
}
_STATUS_TO_RESPONSE = {"401": "Unauthenticated", "403": "Forbidden", "429": "RateLimited"}


def _error_response(description: dict[str, Any]) -> dict[str, Any]:
    response = copy.deepcopy(description)
    response["content"] = {"application/json": {"schema": {"$ref": _REF_PREFIX + "ErrorEnvelope"}}}
    return response


def _refs(node: Any) -> Iterable[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str) and value.startswith(_REF_PREFIX):
                yield value[len(_REF_PREFIX) :]
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _refs(item)


def prune_components(paths: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    """Return the schemas reachable from ``paths`` (transitively), in name order."""
    keep: set[str] = set()
    pending = list(_refs(paths))
    while pending:
        name = pending.pop()
        if name in keep or name not in schemas:
            continue
        keep.add(name)
        pending.extend(_refs(schemas[name]))
    return {name: schemas[name] for name in sorted(keep)}


def _decorate_operation(path: str, operation: dict[str, Any]) -> None:
    responses = operation.setdefault("responses", {})
    for status_code, name in _STATUS_TO_RESPONSE.items():
        responses.setdefault(status_code, {"$ref": f"#/components/responses/{name}"})
    if "{" in path:
        responses.setdefault("404", {"$ref": "#/components/responses/NotFound"})


def build_public_schema(
    full: dict[str, Any], public_operations: set[tuple[str, str]]
) -> dict[str, Any]:
    """Filter ``full`` (the app's OpenAPI dict) to ``public_operations`` and decorate it."""
    paths: dict[str, Any] = {}
    for path, item in sorted(full.get("paths", {}).items()):
        kept = {
            method: copy.deepcopy(operation)
            for method, operation in item.items()
            if method in HTTP_METHODS and (method, path) in public_operations
        }
        if not kept:
            continue
        for operation in kept.values():
            _decorate_operation(path, operation)
        extras = {k: copy.deepcopy(v) for k, v in item.items() if k not in HTTP_METHODS}
        paths[path] = {**extras, **kept}

    schemas = dict(full.get("components", {}).get("schemas", {}))
    schemas["ErrorEnvelope"] = ERROR_ENVELOPE_SCHEMA
    used_tags = sorted(
        {
            tag
            for item in paths.values()
            for method, operation in item.items()
            if method in HTTP_METHODS
            for tag in operation.get("tags", [])
        }
    )
    info = dict(full.get("info", {}))
    info["title"] = PUBLIC_TITLE
    info["description"] = PUBLIC_DESCRIPTION
    return {
        "openapi": full.get("openapi", "3.1.0"),
        "info": info,
        "servers": copy.deepcopy(SERVERS),
        "security": [{"ApiKey": []}, {"ServiceAccountToken": []}],
        "tags": [{"name": tag} for tag in used_tags],
        "paths": paths,
        "components": {
            "schemas": prune_components(paths, schemas) | {"ErrorEnvelope": ERROR_ENVELOPE_SCHEMA},
            "responses": {
                name: _error_response(description) for name, description in COMMON_RESPONSES.items()
            },
            "securitySchemes": copy.deepcopy(SECURITY_SCHEMES),
        },
    }
