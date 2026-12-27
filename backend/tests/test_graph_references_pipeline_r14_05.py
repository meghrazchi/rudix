"""Links at extraction, committed syncs, settings and routing for references (R14-05)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import fitz
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

from app.application.graph.relation_sync import run_relation_sync
from app.core.config import settings
from app.core.settings.graph import GraphSettings
from app.domains.ai.providers import factory as factory_module
from app.domains.graph.services import extraction_routing as routing
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.domains.graph.services.relation_builders import ReferencesBuilder
from app.interfaces.http import admin_graph_references as admin_router
from app.models.document import Document, DocumentChunk
from app.models.document_reference import DocumentReference
from app.workers.ingestion import reference_links
from app.workers.ingestion.reference_links import store_reference_links

pytestmark = pytest.mark.asyncio


def _scope(session: AsyncSession) -> Any:
    @asynccontextmanager
    async def factory() -> Any:
        yield session

    return factory


def _pdf(path: Path) -> Path:
    document = fitz.open()
    page = document.new_page()
    page.insert_link(
        {
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(10, 10, 80, 30),
            "uri": "https://wiki.example.com/p?pageId=4&token=secret",
        }
    )
    document.save(str(path))
    document.close()
    return path


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


def _ctx(session: AsyncSession, document: Document) -> Any:
    return SimpleNamespace(
        document_id=document.id, deps=SimpleNamespace(SessionLocal=_scope(session))
    )


async def test_links_are_stored_without_tokens(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    document = await world.doc(file_type="pdf", filename="a.pdf")
    count = await store_reference_links(
        _ctx(world.session, document), document, _pdf(tmp_path / "a.pdf")
    )
    assert count == 1
    world.session.expire_all()
    stored = (await world.session.execute(select(Document.reference_links))).scalars().first()
    assert stored == [{"url": "https://wiki.example.com/p?pageid=4", "page_number": 1}]


async def test_links_skip_other_types_disabled_graph_and_other_organizations(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _pdf(tmp_path / "a.pdf")
    document = await world.doc(file_type="pdf", filename="a.pdf")
    document_id = document.id
    ctx = _ctx(world.session, document)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    assert await store_reference_links(ctx, document, path) is None
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "graph_references_enabled", False)
    assert await store_reference_links(ctx, document, path) is None
    monkeypatch.setattr(settings, "graph_references_enabled", True)
    text = await world.doc(file_type="txt")
    assert await store_reference_links(_ctx(world.session, text), text, path) is None
    # The write is scoped to the document's organization: a mismatching one writes nothing.
    foreign = SimpleNamespace(file_type="pdf", organization_id=world.orgs[1].id)
    assert await store_reference_links(ctx, foreign, path) == 1
    world.session.expire_all()
    assert (await world.session.get(Document, document_id)).reference_links is None  # type: ignore[union-attr]


async def test_link_failure_never_raises_and_logs_only_the_class(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(
        reference_links,
        "logger",
        SimpleNamespace(warning=lambda event, **kw: logged.append({"event": event, **kw})),
    )
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    document = await world.doc(file_type="pdf")
    assert await store_reference_links(_ctx(world.session, document), document, broken) is None
    assert len(logged) == 1
    assert set(logged[0]) == {"event", "document_id", "error_type"}
    assert "not a pdf" not in str(logged[0])


async def test_sync_commits_what_the_references_builder_stored(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_graph_relation_sync_r14_03 import FakeGraph

    import app.clients.neo4j_client as neo4j_module

    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    source = await world.doc(filename="s.txt")
    target = await world.doc(filename="Handbook.pdf")
    world.session.add(
        DocumentChunk(
            document_id=source.id,
            organization_id=source.organization_id,
            chunk_index=0,
            text="See Handbook for the rules.",
            token_count=1,
            embedding_model="m",
            index_version="v1",
        )
    )
    await world.session.flush()
    org_id, source_id, target_id = source.organization_id, source.id, target.id
    outcome = await run_relation_sync(
        _scope(world.session),
        organization_id=org_id,
        document_id=source_id,
        service=GraphRelationService([ReferencesBuilder()]),
    )
    assert outcome.counts["created"] == 1
    rows = (await world.session.execute(select(DocumentReference))).scalars().all()
    assert [(r.source_document_id, r.target_document_id) for r in rows] == [(source_id, target_id)]
    assert len(fake.relations(str(org_id))) == 1


async def test_identifier_pattern_setting_is_validated() -> None:
    assert GraphSettings().graph_reference_identifier_patterns == [
        r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b"
    ]
    ok = GraphSettings(graph_reference_identifier_patterns=[r"DOC\d+"])
    assert ok.graph_reference_identifier_patterns == [r"DOC\d+"]
    for bad in (["("], [""], ["x" * 201], [r"a*"], [r"A\d"] * 11):
        with pytest.raises(ValidationError):
            GraphSettings(graph_reference_identifier_patterns=bad)


async def test_route_model_profile_overrides_the_extraction_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[UUID] = []

    async def no_profile(session_factory: Any, organization_id: UUID) -> None:
        asked.append(organization_id)

    class Factory:
        def get_chat_provider_for(self, ctx: Any, provider_key: str | None = None) -> str:
            return f"provider:{ctx.task_type}"

    monkeypatch.setattr(settings, "graph_extraction_model_profile", "default")
    monkeypatch.setattr(routing, "_utility_profile", no_profile)
    monkeypatch.setattr(factory_module, "default_provider_factory", Factory())
    org = uuid4()
    route = await routing.resolve_extraction_route(
        org, session_factory=lambda: None, model_profile="utility"
    )
    assert asked == [org]
    assert route.provider == "provider:graph_extraction"
    await routing.resolve_extraction_route(org, session_factory=lambda: None)
    assert asked == [org]


async def test_admin_router_context_helpers_reject_malformed_principals() -> None:
    from fastapi import HTTPException

    bad = SimpleNamespace(organization_id="x", user_id="y")
    with pytest.raises(HTTPException) as caught:
        admin_router._org_id(bad)  # type: ignore[arg-type]
    assert caught.value.status_code == 403
    assert admin_router._user_id(bad) is None  # type: ignore[arg-type]
    assert admin_router._service() is not None
