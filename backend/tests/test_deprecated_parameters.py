"""``search`` and its deprecated aliases ``filename_query`` and ``name_query`` (1.0.0, R10-01).

``search`` is the canonical search parameter of ``GET /documents`` and ``GET /collections``
(as on ``GET /chat/sessions``). The old names keep working, are marked ``deprecated`` in
OpenAPI, answer with ``Deprecation`` and ``Link`` (no ``Sunset``: removal only in /api/v2),
and are counted in ``rudix_deprecated_parameter_requests_total{route,parameter}``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Headers
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.openapi_public import build_public_schema
from app.api.openapi_surface import public_operations
from app.core import deprecation, metrics
from app.core.config import settings
from app.core.errors import register_exception_handlers
from app.main import app
from app.models.enums import OrganizationRole
from tests.list_endpoint_seed import (
    api_client,
    configure_app_auth,
    seed_collection,
    seed_document,
    seed_tenant,
)

DOCUMENTS = "/api/v1/documents"
COLLECTIONS = "/api/v1/collections"
DEPRECATION_VALUE = "@1795824000"  # 2026-11-28T00:00:00Z
LINK_VALUE = f'<{deprecation.DEPRECATED_PARAMETERS_LINK}>; rel="deprecation"'


def _counter(route: str, parameter: str) -> float:
    value = metrics.registry.get_sample_value(
        "rudix_deprecated_parameter_requests_total", {"route": route, "parameter": parameter}
    )
    return value or 0.0


def _assert_deprecated(headers: Headers) -> None:
    assert headers["deprecation"] == DEPRECATION_VALUE
    assert headers["link"] == LINK_VALUE
    assert "sunset" not in headers


def _assert_not_deprecated(headers: Headers) -> None:
    assert "deprecation" not in headers
    assert "sunset" not in headers


def _parameters(schema: dict[str, Any], path: str) -> dict[str, dict[str, Any]]:
    return {param["name"]: param for param in schema["paths"][path]["get"]["parameters"]}


def test_alias_helper_validates_its_arguments() -> None:
    since = date(2026, 11, 28)
    with pytest.raises(ValueError, match="identifier"):
        deprecation.deprecated_query_alias(old="search", new="search", since=since)
    with pytest.raises(ValueError, match="identifier"):
        deprecation.deprecated_query_alias(old="not-a-name", new="search", since=since)
    with pytest.raises(ValueError, match="link"):
        deprecation.QueryParameterAlias(old="q", new="search", since=since, link=" ")
    alias = deprecation.deprecated_query_alias(old="q", new="search", since=since)
    assert alias.headers() == {"Deprecation": DEPRECATION_VALUE, "Link": LINK_VALUE}


@pytest.mark.parametrize(
    ("path", "old", "max_length"),
    [(DOCUMENTS, "filename_query", 255), (COLLECTIONS, "name_query", 120)],
)
def test_openapi_documents_search_and_the_deprecated_alias(
    path: str, old: str, max_length: int
) -> None:
    full = app.openapi()
    public = build_public_schema(
        full, public_operations(app.routes, api_prefix=settings.api_prefix)
    )
    for schema in (full, public):
        params = _parameters(schema, path)
        canonical, alias = params["search"], params[old]
        assert not canonical.get("deprecated", False)
        assert alias["deprecated"] is True
        assert canonical["in"] == alias["in"] == "query"
        assert not canonical.get("required", False)
        assert not alias.get("required", False)
        for param in (canonical, alias):
            string_branch = next(b for b in param["schema"]["anyOf"] if b.get("type") == "string")
            assert string_branch["maxLength"] == max_length


@pytest.mark.asyncio
async def test_documents_search_and_filename_query_alias(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.owner)
    await seed_document(db_session, tenant, filename="handbook.pdf")
    await seed_document(db_session, tenant, filename="pricing.pdf")
    await db_session.commit()
    before = _counter(DOCUMENTS, "filename_query")

    async with api_client(monkeypatch, db_session) as http:
        canonical = await http.get(DOCUMENTS, params={"search": "hand"}, headers=tenant.headers)
        alias = await http.get(DOCUMENTS, params={"filename_query": "hand"}, headers=tenant.headers)
        both_equal = await http.get(
            DOCUMENTS,
            params={"search": "hand", "filename_query": "hand"},
            headers=tenant.headers,
        )
        conflict = await http.get(
            DOCUMENTS,
            params={"search": "hand", "filename_query": "pric"},
            headers=tenant.headers,
        )
        too_long = await http.get(DOCUMENTS, params={"search": "x" * 256}, headers=tenant.headers)
        alias_too_long = await http.get(
            DOCUMENTS, params={"filename_query": "x" * 256}, headers=tenant.headers
        )

    for response in (canonical, alias, both_equal):
        assert response.status_code == 200, response.text
        assert [item["filename"] for item in response.json()["items"]] == ["handbook.pdf"]
    _assert_not_deprecated(canonical.headers)
    _assert_deprecated(alias.headers)
    _assert_deprecated(both_equal.headers)

    assert conflict.status_code == 422, conflict.text
    error = conflict.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert [(d["type"], d["loc"]) for d in error["details"]] == [
        ("conflicting_parameters", ["query", "filename_query"])
    ]
    _assert_deprecated(conflict.headers)

    assert too_long.status_code == 422
    assert alias_too_long.status_code == 422
    # Counted when the alias reached the resolver: alias, both_equal, conflict.
    assert _counter(DOCUMENTS, "filename_query") == before + 3


@pytest.mark.asyncio
async def test_collections_search_and_name_query_alias(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.owner)
    first = await seed_collection(db_session, tenant, documents=[])
    await seed_collection(db_session, tenant, documents=[])
    await db_session.commit()
    async with api_client(monkeypatch, db_session) as http:
        everything = await http.get(COLLECTIONS, headers=tenant.headers)
        name = next(
            item["name"]
            for item in everything.json()["items"]
            if item["collection_id"] == str(first)
        )
        before = _counter(COLLECTIONS, "name_query")
        canonical = await http.get(COLLECTIONS, params={"search": name}, headers=tenant.headers)
        alias = await http.get(COLLECTIONS, params={"name_query": name}, headers=tenant.headers)
        conflict = await http.get(
            COLLECTIONS, params={"search": name, "name_query": "other"}, headers=tenant.headers
        )

    assert everything.json()["total"] == 2
    _assert_not_deprecated(everything.headers)
    for response in (canonical, alias):
        assert response.status_code == 200, response.text
        body = response.json()
        assert [item["collection_id"] for item in body["items"]] == [str(first)]
        assert (body["total"], body["limit"], body["offset"]) == (1, 20, 0)
    _assert_not_deprecated(canonical.headers)
    _assert_deprecated(alias.headers)
    assert conflict.status_code == 422
    assert conflict.json()["error"]["details"][0]["type"] == "conflicting_parameters"
    assert _counter(COLLECTIONS, "name_query") == before + 2


@pytest.mark.asyncio
async def test_alias_counter_is_skipped_when_metrics_are_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    alias = deprecation.deprecated_query_alias(old="q", new="search", since=date(2026, 11, 28))
    probe = FastAPI()
    register_exception_handlers(probe)
    probe.add_middleware(deprecation.DeprecationHeadersMiddleware)

    @probe.get("/probe")
    async def handler(term: str | None = Depends(alias.dependency())) -> dict[str, str | None]:
        return {"term": term}

    async with AsyncClient(transport=ASGITransport(app=probe), base_url="http://t") as http:
        new = await http.get("/probe", params={"search": "a"})
        old = await http.get("/probe", params={"q": "b"})
        neither = await http.get("/probe")
    assert new.json() == {"term": "a"}
    assert old.json() == {"term": "b"}
    assert neither.json() == {"term": None}
    _assert_deprecated(old.headers)
    _assert_not_deprecated(new.headers)
    assert _counter("/probe", "q") == 0.0
