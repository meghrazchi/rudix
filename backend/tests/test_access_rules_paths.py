"""Every place that shows documents follows the saved access rules (docs/22)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from access_rule_support import (
    add_collection,
    add_document,
    add_member,
    add_org,
    add_rule,
    add_synced_document,
    key_principal,
    principal,
)
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.interfaces.http.graph_explorer as graph_http
from app.application.graph.entity_visibility import visible_entity_detail
from app.auth.dependencies import get_current_principal
from app.core.config import settings
from app.db.session import get_db_session
from app.domains.metadata.repositories.metadata import DocumentMetadataRepository
from app.main import app
from app.models.collection import CollectionDocument

pytestmark = pytest.mark.asyncio

V1 = "/api/v1"


@pytest_asyncio.fixture
async def as_principal(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Callable[[Any], AsyncClient]]:
    monkeypatch.setattr(settings, "rate_limit_enabled", False)

    async def _db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:

        def act(who: Any) -> AsyncClient:
            app.dependency_overrides[get_current_principal] = lambda: who
            return client

        yield act
    app.dependency_overrides.clear()


async def test_lists_and_single_documents(
    db_session: AsyncSession, as_principal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.clients.object_storage_client.get_object_storage_client", lambda: None)
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    opened, blocked, private = [await add_document(db_session, org) for _ in range(3)]
    shared = await add_collection(db_session, org, opened, blocked, policy="org_wide")
    vault = await add_collection(db_session, org, private)
    await add_rule(db_session, "deny", org, who="member", what=blocked)
    client = as_principal(principal(org, user))

    async def listed(url: str) -> set[str]:
        response = await client.get(url)
        assert response.status_code == 200
        return {item["document_id"] for item in response.json()["items"]}

    assert await listed(f"{V1}/documents") == {str(opened.id)}
    assert await listed(f"{V1}/collections/{shared.id}/documents") == {str(opened.id)}
    for path in ("", "/chunks", "/status", "/versions", "/metadata", "/download"):
        assert (await client.get(f"{V1}/documents/{blocked.id}{path}")).status_code == 404
    change = await client.put(f"{V1}/documents/{blocked.id}/metadata", json={"values": []})
    assert change.status_code == 404
    assert (await client.get(f"{V1}/documents/{opened.id}/metadata")).status_code == 200

    assert (await client.get(f"{V1}/collections/{vault.id}")).status_code == 404
    await add_rule(db_session, "allow", org, who=user, what=vault, of="collection")
    assert (await client.get(f"{V1}/collections/{vault.id}")).status_code == 200
    assert await listed(f"{V1}/collections/{vault.id}/documents") == {str(private.id)}
    assert await listed(f"{V1}/documents") == {str(opened.id), str(private.id)}
    # Reading does not include the file itself; without storage an allowed download is a 503.
    assert (await client.get(f"{V1}/documents/{private.id}/download")).status_code == 404
    await add_rule(db_session, "allow", org, who=user, what=private, action="export")
    assert (await client.get(f"{V1}/documents/{private.id}/download")).status_code == 503

    as_principal(key_principal(org, user, "collections:view"))
    assert await listed(f"{V1}/collections/{shared.id}/documents") == {str(opened.id)}


async def test_a_block_on_downloads_leaves_reading(
    db_session: AsyncSession, as_principal: Any
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    await add_rule(db_session, "deny", org, who=user, what=document, action="export")
    client = as_principal(principal(org, user))
    assert (await client.get(f"{V1}/documents/{document.id}")).status_code == 200
    assert (await client.get(f"{V1}/documents/{document.id}/download")).status_code == 404


async def test_documents_found_by_metadata(
    db_session: AsyncSession, as_principal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    opened, blocked = await add_document(db_session, org), await add_document(db_session, org)
    await add_rule(db_session, "deny", org, who=user, what=blocked)
    found = AsyncMock(return_value=[blocked.id, opened.id])
    monkeypatch.setattr(DocumentMetadataRepository, "list_documents_by_metadata", found)
    client = as_principal(principal(org, user))
    response = await client.get(f"{V1}/admin/metadata/filter-documents?filter=a:b")
    assert response.json() == {"document_ids": [str(opened.id)]}


async def test_connected_sources_in_the_picker(db_session: AsyncSession, as_principal: Any) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    first, _ = await add_synced_document(db_session, org, policy="open")
    second, _ = await add_synced_document(db_session, org, policy="open")
    await add_rule(db_session, "deny", org, who=user, what=first, of="connector")
    client = as_principal(principal(org, user))
    items = (await client.get(f"{V1}/connectors/available")).json()["items"]
    assert [item["id"] for item in items] == [str(second.id)]


def _detail(*documents: str) -> dict[str, Any]:
    return {
        "entity": {"entity_id": "e", "canonical_name": "Acme"},
        "aliases": [{"alias_id": "a", "entity_id": "e", "alias_name": "A"}],
        "evidence": [
            {"chunk_id": d, "source_document_id": d, "evidence_text": "quote"} for d in documents
        ],
        "relationships": [
            {
                "from_entity_id": "e",
                "rel_type": "OWNS",
                "to_entity_id": "f",
                "properties": {"source_document_id": d, "evidence_text": "quote"},
            }
            for d in documents
        ],
        "connected_documents": [{"document_id": d} for d in documents],
        "connected_entities": [],
        "summary": {"evidence_count": len(documents), "relationship_count": len(documents)},
    }


async def test_the_graph_quotes_only_readable_documents(
    db_session: AsyncSession, as_principal: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    opened, blocked = await add_document(db_session, org), await add_document(db_session, org)
    await add_rule(db_session, "deny", org, who=user, what=blocked)
    detail = _detail(str(opened.id), str(blocked.id), "not-an-id")
    service = SimpleNamespace(
        is_available=lambda: True,
        get_entity_detail=AsyncMock(return_value=detail),
        get_document_insights=AsyncMock(return_value={}),
    )
    monkeypatch.setattr(graph_http, "_graph_service", lambda: service)
    client = as_principal(principal(org, user))

    body = (await client.get(f"{V1}/graph/entities/e")).json()
    assert [e["source_document_id"] for e in body["evidence"]] == [str(opened.id)]
    assert [d["document_id"] for d in body["connected_documents"]] == [str(opened.id)]
    assert [bool(r["properties"]) for r in body["relationships"]] == [True, False, False]
    assert len(body["aliases"]) == 1
    assert body["summary"]["evidence_count"] == 1 and body["summary"]["relationship_count"] == 3
    insights = f"{V1}/graph/documents/{{}}/insights"
    assert (await client.get(insights.format(opened.id))).status_code == 200
    assert (await client.get(insights.format(blocked.id))).status_code == 404

    admin = principal(org, user, "admin")
    assert await visible_entity_detail(db_session, principal=admin, detail=detail) is detail


async def test_chat_answers_follow_a_new_rule_at_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    [(document_id, _)] = world.seeded.values()

    async def cited() -> set[str]:
        ctx = await run_pipeline(db_session, world.principal)
        used = {str(chunk.document_id) for chunk in ctx.retrieval.retrieved_chunks}
        shown = {str(citation.document_id) for citation in ctx.generation.citations}
        assert used <= shown  # an answer from the cache retrieves nothing again
        return shown

    assert await cited() == {str(document_id)}
    assert await cited() == {str(document_id)}  # from the cache
    for action in ("cite", "search", "read_only"):
        rule = await add_rule(
            db_session, "deny", world.organization, who="member", what=document_id, action=action
        )
        await db_session.commit()
        assert await cited() == set()
        rule.status = "revoked"
        await db_session.commit()
        assert await cited() == {str(document_id)}


async def test_chat_uses_a_private_document_with_an_allow_rule(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    [(document_id, _)] = world.seeded.values()
    collection = await add_collection(db_session, world.organization)
    db_session.add(CollectionDocument(collection_id=collection.id, document_id=document_id))
    await db_session.commit()

    async def used() -> bool:
        ctx = await run_pipeline(db_session, world.principal, document_ids=[str(document_id)])
        return bool(ctx.retrieval.retrieved_chunks)

    assert not await used()
    await add_rule(db_session, "allow", world.organization, who=world.user, what=document_id)
    await db_session.commit()
    assert not await used()  # reading only
    await add_rule(
        db_session, "allow", world.organization, who=world.user, what=document_id, action="cite"
    )
    await db_session.commit()
    assert await used()
