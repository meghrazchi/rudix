"""References builder (R14-05): matching, ambiguity, review, isolation, utility pass."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

from app.core.config import settings
from app.domains.documents.extraction.reference_extractor import Mention
from app.domains.graph.repositories.document_reference_repository import (
    DesiredReference,
    DocumentReferenceRepository,
)
from app.domains.graph.services import reference_resolution as resolution
from app.domains.graph.services.reference_utility import ReferenceUtilityResolver
from app.domains.graph.services.relation_builders import ReferencesBuilder
from app.models.connector import ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.document_reference import DocumentReference

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


async def _chunk(
    world: World, document: Document, text: str, index: int = 0, **extra: Any
) -> DocumentChunk:
    chunk = DocumentChunk(
        document_id=document.id,
        organization_id=document.organization_id,
        chunk_index=index,
        text=text,
        token_count=1,
        embedding_model="m",
        index_version=extra.pop("index_version", "v1"),
        page_number=extra.pop("page_number", 2),
        **extra,
    )
    world.session.add(chunk)
    await world.session.flush()
    return chunk


async def _rows(world: World) -> list[DocumentReference]:
    result = await world.session.execute(select(DocumentReference).order_by(DocumentReference.id))
    return list(result.scalars())


def _edges(relations: Any) -> dict[tuple[str, str], Any]:
    return {(r.from_id, r.to_id): r for r in relations}


async def test_exact_title_becomes_an_edge_with_position(world: World) -> None:
    source = await world.doc(filename="notes.txt")
    target = await world.doc(filename="Data Retention Policy.pdf")
    chunk = await _chunk(world, source, 'Please see "Data Retention Policy" for the rules.')
    relations = await ReferencesBuilder().build(world.session, source)
    edge = _edges(relations)[(str(source.id), str(target.id))]
    assert edge.confidence == 0.9
    assert edge.source.value == "text"
    assert edge.properties == {
        "match": "exact_title",
        "anchor": "Data Retention Policy",
        "page_number": 2,
        "chunk_id": str(chunk.id),
    }
    # The edge belongs to the source: the target's own sync does not return it.
    assert list(await ReferencesBuilder().build(world.session, target)) == []


async def test_filename_normalized_title_and_identifier_matches(world: World) -> None:
    source = await world.doc(filename="s.txt")
    by_name = await world.doc(filename="handbook.pdf")
    by_norm = await world.doc(filename="Security_Standard-v2.docx")
    by_id = await world.doc(filename="POL-0012 retention.pdf")
    await _chunk(
        world,
        source,
        "See handbook.pdf. Refer to Security Standard v2 today. Rules in pol 0012 and POL-0012.",
    )
    edges = _edges(await ReferencesBuilder().build(world.session, source))
    assert edges[(str(source.id), str(by_name.id))].properties["match"] == "filename"
    assert edges[(str(source.id), str(by_norm.id))].properties["match"] == "normalized_title"
    assert edges[(str(source.id), str(by_norm.id))].confidence == 0.75
    assert edges[(str(source.id), str(by_id.id))].properties["match"] == "identifier"
    assert edges[(str(source.id), str(by_id.id))].confidence == 0.85


async def test_links_match_connector_item_urls_and_document_source(world: World) -> None:
    item = ExternalItem(
        organization_id=world.orgs[0].id,
        connection_id=uuid4(),
        provider_item_id="p1",
        item_type="wiki_page",
        title="Page",
        source_url="https://Wiki.example.com/page?pageId=7&x=1",
        content_hash="0" * 64,
        source_updated_at=world.session.info.get("now") or __import__("datetime").datetime.now(),
    )
    world.session.add(item)
    await world.session.flush()
    wiki = await world.doc(filename="w.txt", connector_external_item_id=item.id)
    other = await world.doc(filename="o.txt", source="https://files.example.com/a_b%")
    unrelated = await world.doc(filename="u.txt", source="not a url")
    source = await world.doc(
        filename="s.txt",
        reference_links=[
            {"url": "https://wiki.example.com/page?pageid=7", "page_number": 1},
            {"url": "https://files.example.com/a_b%", "page_number": None},
            {"url": "https://unknown.example.com/x"},
            "junk",
            {"url": 5},
        ],
    )
    await _chunk(world, source, "https://wiki.example.com/page?pageId=7.")
    edges = _edges(await ReferencesBuilder().build(world.session, source))
    assert set(edges) == {(str(source.id), str(wiki.id)), (str(source.id), str(other.id))}
    link_edge = edges[(str(source.id), str(wiki.id))]
    assert link_edge.confidence == 0.95
    assert link_edge.properties["match"] == "url"
    assert str(unrelated.id) not in {to for _, to in edges}


async def test_ambiguous_title_is_a_candidate_until_approved(world: World) -> None:
    source = await world.doc(filename="s.txt")
    first = await world.doc(filename="policy-a.pdf")
    second = await world.doc(filename="policy a.docx")
    await _chunk(world, source, "See Policy A for details.")
    builder = ReferencesBuilder()
    assert list(await builder.build(world.session, source)) == []
    rows = await _rows(world)
    assert {row.status for row in rows} == {"pending"}
    assert {row.confidence for row in rows} == {0.4}
    assert {row.candidate_count for row in rows} == {2}
    assert {row.target_document_id for row in rows} == {first.id, second.id}
    approver = world.users[0].id
    chosen = next(r for r in rows if r.target_document_id == first.id)
    repository = DocumentReferenceRepository()
    changed = await repository.decide(
        world.session, chosen, approve=True, reviewer_id=approver, approved_confidence=0.9
    )
    assert len(changed) == 2
    edge = _edges(await builder.build(world.session, source))[(str(source.id), str(first.id))]
    assert edge.confidence == 0.9
    assert edge.properties["reviewed"] is True
    states = {r.target_document_id: r.status for r in await _rows(world)}
    assert states == {first.id: "approved", second.id: "rejected"}
    # A rescan keeps both decisions.
    await builder.build(world.session, source)
    assert {r.target_document_id: r.status for r in await _rows(world)} == states


async def test_rejected_candidate_survives_and_is_never_an_edge(world: World) -> None:
    source = await world.doc(filename="s.txt")
    target = await world.doc(filename="Handbook.pdf")
    await _chunk(world, source, "See Handbook now.")
    builder = ReferencesBuilder()
    assert len(await builder.build(world.session, source)) == 1
    repository = DocumentReferenceRepository()
    row = (await _rows(world))[0]
    await repository.decide(
        world.session, row, approve=False, reviewer_id=world.users[0].id, approved_confidence=0.9
    )
    assert list(await builder.build(world.session, source)) == []
    # The mention disappears: the rejected row stays, nothing else does.
    chunk = (await world.session.execute(select(DocumentChunk))).scalars().one()
    chunk.text = "nothing here"
    await world.session.flush()
    assert list(await builder.build(world.session, source)) == []
    assert [(r.status, r.target_document_id) for r in await _rows(world)] == [
        ("rejected", target.id)
    ]


async def test_stale_rows_are_removed_and_a_scan_without_mentions_clears(world: World) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="Handbook.pdf")
    chunk = await _chunk(world, source, "See Handbook now.")
    builder = ReferencesBuilder()
    assert len(await builder.build(world.session, source)) == 1
    chunk.text = "no references"
    await world.session.flush()
    assert list(await builder.build(world.session, source)) == []
    assert await _rows(world) == []


async def test_other_organizations_and_inactive_documents_never_match(world: World) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(org=1, filename="Handbook.pdf")
    await world.doc(filename="Gone.pdf", status="deleted")
    await _chunk(world, source, "See Handbook and refer to Gone.")
    assert list(await ReferencesBuilder().build(world.session, source)) == []
    assert await _rows(world) == []
    foreign = await world.doc(org=1, filename="f.txt")
    await _chunk(world, foreign, "See Handbook.", index=0)
    found = _edges(await ReferencesBuilder().build(world.session, foreign))
    assert len(found) == 1
    # An organization's edges list only its own documents.
    assert {r.organization_id for r in await _relations(world, foreign)} == {str(world.orgs[1].id)}
    assert list(await ReferencesBuilder().build(world.session, source)) == []


async def _relations(world: World, document: Document) -> Any:
    return await ReferencesBuilder().build(world.session, document)


async def test_edges_to_inactive_targets_are_dropped(world: World) -> None:
    source = await world.doc(filename="s.txt")
    target = await world.doc(filename="Handbook.pdf")
    await _chunk(world, source, "See Handbook now.")
    repository = DocumentReferenceRepository()
    builder = ReferencesBuilder(repository=repository)
    assert len(await builder.build(world.session, source)) == 1
    target.status = "deleting"
    await world.session.flush()
    rows = await repository.outgoing_edge_rows(
        world.session, world.orgs[0].id, source.id, inactive=("deleting",)
    )
    assert rows == []


async def test_disabled_setting_returns_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="Handbook.pdf")
    await _chunk(world, source, "See Handbook now.")
    monkeypatch.setattr(settings, "graph_references_enabled", False)
    assert list(await ReferencesBuilder().build(world.session, source)) == []
    assert await _rows(world) == []


async def test_scan_is_capped_in_mentions_and_text(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await world.doc(filename="s.txt")
    for name in ("One.pdf", "Two.pdf", "Three.pdf"):
        await world.doc(filename=name)
    await _chunk(world, source, "See One now. See Two now.", index=0)
    await _chunk(world, source, "See Three now.", index=1)
    monkeypatch.setattr(settings, "graph_reference_max_mentions", 2)
    edges = await ReferencesBuilder().build(world.session, source)
    assert {r.properties["anchor"] for r in edges} == {"One", "Two"}
    monkeypatch.setattr(settings, "graph_reference_max_mentions", 50)
    monkeypatch.setattr(settings, "graph_reference_max_text_chars", 1000)
    repository = DocumentReferenceRepository()
    chunks = await repository.chunk_texts(world.session, source.id, max_chars=20)
    assert [len(c.text) for c in chunks] == [20]


async def test_chunk_selection_skips_children_tables_and_old_versions(world: World) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="Alpha.pdf")
    await world.doc(filename="Beta.pdf")
    await world.doc(filename="Gamma.pdf")
    await _chunk(world, source, "See Alpha now.", index=0, index_version="v1")
    await _chunk(world, source, "See Gamma now.", index=0, index_version="v0")
    await _chunk(world, source, "See Beta now.", index=1, chunk_level=1)
    await _chunk(world, source, "See Beta now.", index=2, chunk_type="table")
    edges = await ReferencesBuilder().build(world.session, source)
    assert {r.properties["anchor"] for r in edges} == {"Alpha"}


class _FakeUtility(ReferenceUtilityResolver):
    def __init__(self, answers: list[str | None]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, list[str]]] = []

    async def pick(self, mention: str, filenames: Any) -> int | None:
        self.calls.append((mention, list(filenames)))
        answer = self.answers.pop(0)
        return None if answer is None else list(filenames).index(answer)


async def test_utility_pass_resolves_once_and_respects_the_call_budget(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="policy-a.pdf")
    wanted = await world.doc(filename="policy a.docx")
    await world.doc(filename="guide-b.pdf")
    await world.doc(filename="guide b.docx")
    await _chunk(world, source, "See Policy A. Refer to Guide B.")
    monkeypatch.setattr(settings, "graph_reference_utility_resolution", True)
    monkeypatch.setattr(settings, "graph_reference_utility_max_calls", 1)
    fake = _FakeUtility(["policy a.docx", None])
    builder = ReferencesBuilder(utility_factory=lambda org: fake)
    edges = _edges(await builder.build(world.session, source))
    assert len(fake.calls) == 1
    edge = edges[(str(source.id), str(wanted.id))]
    assert (edge.confidence, edge.source.value, edge.properties["match"]) == (0.7, "llm", "utility")
    assert len(edges) == 1
    # The second run reuses the earlier choice and makes no call.
    again = _edges(await builder.build(world.session, source))
    assert set(again) == set(edges)
    assert len(fake.calls) == 1


async def test_utility_pass_without_a_choice_keeps_candidates(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="policy-a.pdf")
    await world.doc(filename="policy a.docx")
    await _chunk(world, source, "See Policy A.")
    monkeypatch.setattr(settings, "graph_reference_utility_resolution", True)
    fake = _FakeUtility([None])
    assert (
        list(await ReferencesBuilder(utility_factory=lambda org: fake).build(world.session, source))
        == []
    )
    assert {r.status for r in await _rows(world)} == {"pending"}


async def test_default_utility_factory_builds_a_resolver(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.graph.services.relation_builders import references

    resolver = references._default_utility(UUID(int=1))
    assert isinstance(resolver, ReferenceUtilityResolver)


async def test_review_listing_scopes_to_the_organization(world: World) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="policy-a.pdf")
    await world.doc(filename="policy a.docx")
    await _chunk(world, source, "See Policy A.")
    await ReferencesBuilder().build(world.session, source)
    repository = DocumentReferenceRepository()
    mine, total = await repository.list_for_review(
        world.session, world.orgs[0].id, status="pending", limit=10, offset=0
    )
    assert total == len(mine) == 2
    none, count = await repository.list_for_review(
        world.session, world.orgs[1].id, status=None, limit=10, offset=0
    )
    assert (none, count) == ([], 0)
    assert await repository.get(world.session, world.orgs[1].id, mine[0].id) is None
    assert (await repository.get(world.session, world.orgs[0].id, mine[0].id)) is not None


async def test_utility_pass_skips_the_call_without_two_named_candidates() -> None:
    fake = _FakeUtility([])
    match = resolution.Match(Mention("url", "https://x.example.com"), "url", "a", "h", ("x", "y"))
    builder = ReferencesBuilder(utility_factory=lambda org: fake)
    assert await builder._utility_choice(fake, resolution.TargetIndex([], [], {}), match) is None
    assert fake.calls == []


async def test_approval_replaces_the_utility_pick(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await world.doc(filename="s.txt")
    await world.doc(filename="policy-a.pdf")
    picked = await world.doc(filename="policy a.docx")
    await _chunk(world, source, "See Policy A.")
    monkeypatch.setattr(settings, "graph_reference_utility_resolution", True)
    fake = _FakeUtility(["policy a.docx"])
    builder = ReferencesBuilder(utility_factory=lambda org: fake)
    await builder.build(world.session, source)
    rows = await _rows(world)
    other = next(r for r in rows if r.target_document_id != picked.id)
    other.status = "pending"
    await world.session.flush()
    await DocumentReferenceRepository().decide(
        world.session, other, approve=True, reviewer_id=None, approved_confidence=0.9
    )
    edges = _edges(await builder.build(world.session, source))
    assert set(edges) == {(str(source.id), str(other.target_document_id))}
    assert len(fake.calls) == 1


async def test_review_hides_pairs_with_an_inactive_document(world: World) -> None:
    source = await world.doc(filename="s.txt")
    first = await world.doc(filename="policy-a.pdf")
    await world.doc(filename="policy a.docx")
    await _chunk(world, source, "See Policy A.")
    await ReferencesBuilder().build(world.session, source)
    repository = DocumentReferenceRepository()
    first.status = "deleted"
    await world.session.flush()
    rows, total = await repository.list_for_review(
        world.session, world.orgs[0].id, status=None, limit=10, offset=0, inactive=["deleted"]
    )
    assert total == len(rows) == 1
    hidden = next(r for r in await _rows(world) if r.target_document_id == first.id)
    assert await repository.get(world.session, world.orgs[0].id, hidden.id) is hidden
    assert (
        await repository.get(world.session, world.orgs[0].id, hidden.id, inactive=["deleted"])
        is None
    )


async def test_conflicting_insert_leaves_the_session_usable(world: World) -> None:
    source = await world.doc(filename="s.txt")
    target = await world.doc(filename="Handbook.pdf")
    await _chunk(world, source, "See Handbook.")
    await ReferencesBuilder().build(world.session, source)
    repository = DocumentReferenceRepository()
    stored = (await _rows(world))[0]
    desired = DesiredReference(
        target_id=target.id,
        match_kind="exact_title",
        mention_hash=stored.mention_hash,
        anchor="Handbook",
        page_number=None,
        chunk_id=None,
        confidence=0.9,
        candidate_count=1,
        status="resolved",
    )

    async def _stale(session: AsyncSession, source_id: UUID) -> list[DocumentReference]:
        return []  # a concurrent scan inserted the row after this one looked

    repository.for_source = _stale  # type: ignore[method-assign]
    with pytest.raises(IntegrityError):
        await repository.replace_for_source(world.session, world.orgs[0].id, source.id, [desired])
    assert len(await _rows(world)) == 1
