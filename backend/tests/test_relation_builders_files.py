"""Relations between files from names, text and connector items (PostgreSQL only)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

from app.core.config import settings
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.domains.graph.services.relation_builders import metadata_relation_service, references
from app.domains.graph.services.relation_builders.identifiers import MAX_HOLDERS
from app.domains.graph.services.relation_builders.stated import same_owner
from app.domains.graph.services.relation_builders.versions import VersionsBuilder
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.document_reference import DocumentReference
from app.models.document_relation import DocumentLinkKey, StoredDocumentRelation
from app.models.outbox import OutboxMessage

pytestmark = pytest.mark.asyncio

RULES = " ".join(f"Rule number {word} applies to every office." for word in "abcdefgh")


class Files(World):
    service: GraphRelationService

    async def file(self, name: str, text: str = "", org: int = 0, **fields: Any) -> Document:
        document = await self.doc(org, filename=name, **fields)
        self.session.add(
            DocumentChunk(
                document_id=document.id,
                organization_id=document.organization_id,
                chunk_index=0,
                text=text,
                token_count=1,
                embedding_model="m",
                index_version=settings.document_index_version,
            )
        )
        await self.session.flush()
        return document

    async def sync(self, *documents: Document) -> None:
        for document in documents:
            result = await self.service.sync_document(
                self.session, document.organization_id, document.id
            )
            assert result.status.value == "synced"

    async def relations(self, *types: str) -> dict[tuple[str, UUID, UUID], dict[str, Any]]:
        rows = (await self.session.execute(select(StoredDocumentRelation))).scalars()
        return {
            (r.relation_type, r.from_document_id, r.to_document_id): r.properties_json
            for r in rows
            if not types or r.relation_type in types
        }

    async def item(self, provider_id: str, title: str, parent: str | None = None, **f: Any) -> UUID:
        if not hasattr(self, "connection"):
            provider = ConnectorProvider(key=uuid4().hex, display_name="P", auth_type="oauth2")
            self.session.add(provider)
            await self.session.flush()
            self.connection = ConnectorConnection(
                organization_id=self.orgs[0].id, provider_id=provider.id, display_name="C"
            )
            self.session.add(self.connection)
            await self.session.flush()
        item = ExternalItem(
            organization_id=self.orgs[0].id,
            connection_id=f.pop("connection_id", self.connection.id),
            provider_item_id=provider_id,
            provider_parent_id=parent,
            item_type="issue",
            title=title,
            source_url=f.pop("url", f"https://t.example/browse/{provider_id}"),
            content_hash="0" * 64,
            source_updated_at=datetime.now(UTC),
            metadata_json=f,
        )
        self.session.add(item)
        await self.session.flush()
        return item.id


@pytest.fixture
async def files(db_session: AsyncSession) -> Files:
    world = Files(db_session)
    await world.org()
    await world.org()
    world.service = metadata_relation_service()
    return world


async def test_versions_follow_the_number_not_the_upload_order(files: Files) -> None:
    third = await files.file("Policy v3.pdf", RULES)
    first = await files.file("Policy v1.pdf", RULES)
    await files.sync(third, first)
    assert set(await files.relations()) == {("VERSION_OF", third.id, first.id)}
    middle = await files.file("Policy_v2 (1).pdf", RULES)
    await files.sync(middle)
    # The two that were neighbours are matched again, and their direct link goes.
    queued = (await files.session.execute(select(OutboxMessage))).scalars().all()
    assert {row.kwargs["document_id"] for row in queued} == {str(first.id), str(third.id)}
    await files.sync(first, third)
    versions = await files.relations("VERSION_OF")
    assert set(versions) == {
        ("VERSION_OF", third.id, middle.id),
        ("VERSION_OF", middle.id, first.id),
    }
    assert all(properties == {"same_owner": True} for properties in versions.values())


async def test_a_common_name_is_no_version(files: Files) -> None:
    one = await files.file("README.txt", "How to order chairs for the first floor.")
    two = await files.file("README.txt", "Rules for the car park behind the building.")
    empty = await files.file("Policy v1.pdf", "")
    other = await files.file("Policy v2.pdf", RULES)
    await files.sync(one, two, empty, other)
    # Without text to compare, the version numbers in the names decide.
    assert set(await files.relations()) == {("VERSION_OF", other.id, empty.id)}


async def test_two_source_items_with_one_name_are_two_files(files: Files) -> None:
    one = await files.file(
        "notes.txt", RULES, connector_external_item_id=await files.item("a", "notes.txt")
    )
    two = await files.file(
        "notes.txt", RULES, connector_external_item_id=await files.item("b", "notes.txt")
    )
    await files.sync(one, two)
    assert await files.relations("VERSION_OF") == {}


async def test_a_copy_belongs_to_its_original_not_to_the_chain(files: Files) -> None:
    old = await files.file("Policy v1.pdf", RULES, checksum="1")
    new = await files.file("Policy v2.pdf", RULES + " New.", checksum="2")
    copy = await files.file("Policy v2 (1).pdf", RULES + " New.", checksum="2")
    await files.sync(old, new, copy)
    assert set(await files.relations("VERSION_OF", "DUPLICATE_OF")) == {
        ("VERSION_OF", new.id, old.id),
        ("DUPLICATE_OF", copy.id, new.id),
    }


async def test_another_persons_new_version_is_marked(files: Files) -> None:
    old = await files.file("Policy v1.pdf", RULES)
    new = await files.file("Policy v2.pdf", RULES, uploaded_by_user_id=files.users[1].id)
    claim = await files.file(
        "Claim.pdf", "This text replaces “Policy v1”.", uploaded_by_user_id=files.users[1].id
    )
    await files.sync(old, new, claim)
    found = await files.relations("VERSION_OF", "SUPERSEDES")
    assert found[("VERSION_OF", new.id, old.id)] == {}
    assert "same_owner" not in found[("SUPERSEDES", claim.id, old.id)]


async def test_replaced_and_amended_are_read_from_the_text(files: Files) -> None:
    # The documents that name the others come first.
    guide = await files.file("Guide 2025.docx", "This guide replaces the “Guide 2024”.")
    amendment = await files.file("Amendment 1.pdf", "This amendment changes the “Lease North”.")
    left = await files.file("Rules old.pdf", "Superseded by “Rules new” since May.")
    old = await files.file("Guide 2024.docx", "Ask in room 4.")
    lease = await files.file("Lease North.pdf", "The rent is due monthly.")
    new = await files.file("Rules new.pdf", "Wear a badge.")
    await files.sync(guide, amendment, left, old, lease, new)
    waiting = (await files.session.execute(select(OutboxMessage))).scalars().all()
    assert {row.kwargs["document_id"] for row in waiting} == {
        str(guide.id),
        str(amendment.id),
        str(left.id),
    }
    await files.sync(guide, amendment, left)
    found = await files.relations()
    assert set(found) == {
        ("SUPERSEDES", guide.id, old.id),
        ("AMENDS", amendment.id, lease.id),
        ("SUPERSEDES", new.id, left.id),
    }
    assert found[("AMENDS", amendment.id, lease.id)] == {
        "match": "exact_title",
        "anchor": "Lease North",
        "same_owner": True,
    }


async def test_tickets_their_files_and_links(files: Files) -> None:
    issue = await files.file(
        "OPS-7_ Login fails.txt",
        "The login page is blank.",
        connector_external_item_id=await files.item(
            "OPS-7", "OPS-7: Login fails", issue_key="OPS-7", links=["blocks OPS-8"]
        ),
    )
    log = await files.file(
        "trace.txt",
        "code 1104",
        connector_external_item_id=await files.item("att-1", "trace.txt", parent="OPS-7"),
    )
    following = await files.file(
        "OPS-8_ Release.txt",
        "Release on Monday.",
        connector_external_item_id=await files.item("OPS-8", "OPS-8: Release", issue_key="OPS-8"),
    )
    stray = await files.file(
        "stray.txt",
        connector_external_item_id=await files.item(
            "att-2", "stray.txt", parent="OPS-7", connection_id=uuid4()
        ),
    )
    lost = await files.file("lost.txt", connector_external_item_id=uuid4())
    await files.sync(issue, log, following, stray, lost, issue)
    found = await files.relations()
    assert set(found) == {
        ("PART_OF", log.id, issue.id),
        ("REFERENCES", issue.id, following.id),
    }
    assert found[("REFERENCES", issue.id, following.id)]["anchor"] == "blocks OPS-8"


async def test_one_number_in_two_files_until_many_hold_it(files: Files) -> None:
    order = await files.file("scan-1.pdf", "Order PO-4711 is delivered on day 4. See ISO-27001.")
    invoice = await files.file("scan-2.pdf", "Invoice for PO-4711: 90 euros. See ISO-27001.")
    foreign = await files.file("scan-3.pdf", "PO-4711", org=1)
    await files.sync(order, invoice, foreign)
    shared = await files.relations("SHARES_IDENTIFIER")
    assert len(shared) == 1 and list(shared.values()) == [{"anchor": "PO-4711"}]
    many = [await files.file(f"scan-{n + 10}.pdf", "PO-4711") for n in range(MAX_HOLDERS)]
    await files.sync(*many)
    shared = await files.relations("SHARES_IDENTIFIER")
    left = {doc_id for _type, *pair in shared for doc_id in pair}
    waiting = (await files.session.execute(select(OutboxMessage))).scalars().all()
    assert left == {UUID(row.kwargs["document_id"]) for row in waiting}
    await files.sync(order, invoice, *many)
    assert await files.relations("SHARES_IDENTIFIER") == {}
    # The number becomes the name of a document: the reference says it all.
    ticket = await files.file("PO-4712 order.pdf", "first")
    one, two = [await files.file(f"mail-{n}.txt", "About PO-4712") for n in range(2)]
    await files.sync(ticket, one, two)
    assert await files.relations("SHARES_IDENTIFIER") == {}
    assert ("REFERENCES", one.id, ticket.id) in await files.relations("REFERENCES")


@pytest.mark.parametrize("target_first", [True, False])
async def test_a_title_in_plain_prose_is_found_in_either_order(
    files: Files, monkeypatch: pytest.MonkeyPatch, target_first: bool
) -> None:
    text = "Costs follow the Travel Expense Guide. Travel Expense Guide is short. Our Team Plan."
    memo = await files.file("memo.txt", text)
    guide = await files.file("Travel Expense Guide v2.pdf", "first")
    await files.file("Team.pdf", "x")
    await files.file("Travel Expense Guide.pdf", "foreign", org=1)
    expected = ("REFERENCES", memo.id, guide.id)
    if target_first:
        await files.sync(guide, memo)
    else:
        await files.sync(memo)
        assert await files.relations() == {}
        await files.sync(guide)
        (event,) = (await files.session.execute(select(OutboxMessage))).scalars()
        assert event.kwargs["document_id"] == str(memo.id)
        await files.sync(memo)
    assert set(await files.relations()) == {expected}
    # The number of beginnings looked up for one document is bounded.
    monkeypatch.setattr(references, "_MAX_TITLE_STARTS", 0)
    await files.sync(memo)
    assert await files.relations() == {}


def test_who_owns_two_files() -> None:
    ann, bob, one, two = (uuid4() for _ in range(4))
    assert same_owner((ann, None), (ann, None)) and not same_owner((ann, None), (bob, None))
    assert not same_owner((None, None), (None, None))
    assert same_owner((ann, one), (bob, one)) and not same_owner((ann, one), (ann, two))
    assert not same_owner((ann, one), (ann, None))


async def test_a_stated_relation_needs_no_words(files: Files) -> None:
    old, new = await files.file("a.pdf", "x"), await files.file("b.pdf", "y")
    files.session.add(
        DocumentReference(
            organization_id=old.organization_id,
            source_document_id=new.id,
            target_document_id=old.id,
            match_kind="normalized_title",
            mention_hash="0" * 64,
            anchor="",
            confidence=0.9,
            candidate_count=1,
            status="approved",
            intent="replaces",
        )
    )
    await files.session.flush()
    found = await VersionsBuilder().build(files.session, new)
    assert [(r.from_id, r.to_id) for r in found] == [(str(new.id), str(old.id))]
    assert "anchor" not in found[0].properties


async def test_the_title_in_the_source_is_no_version_by_itself(files: Files) -> None:
    first = await files.file(
        "export-1.pdf", RULES, connector_external_item_id=await files.item("1", "Travel Policy v1")
    )
    second = await files.file("Travel Policy v2.pdf", RULES)
    await files.sync(first, second)
    assert await files.relations("VERSION_OF") == {}


async def test_one_name_for_two_unrelated_files_is_a_question(files: Files) -> None:
    for text in ("one", "two"):
        await files.sync(await files.file("Handbook.pdf", f"{text} {uuid4()}"))
    note = await files.file("note.txt", "Read “Handbook”.")
    await files.sync(note)
    assert await files.relations("REFERENCES") == {}
    rows = (await files.session.execute(select(DocumentReference))).scalars().all()
    assert [row.status for row in rows] == ["pending", "pending"]


async def test_a_name_means_the_current_version(files: Files) -> None:
    old = await files.file("Travel Policy v1.pdf", RULES)
    new = await files.file("Travel Policy v2.pdf", RULES)
    note = await files.file("note.txt", "Follow the “Travel Policy”.")
    await files.sync(old, new, note)
    assert set(await files.relations("REFERENCES")) == {("REFERENCES", note.id, new.id)}


async def test_documents_without_keys_are_found_by_name_and_link(files: Files) -> None:
    """Files indexed before the upgrade have no keys until their first sync."""
    named = await files.file("Handbook.pdf")
    linked = await files.file(
        "page.txt",
        connector_external_item_id=await files.item("p1", "Page", url="https://w.example/p1"),
    )
    titled = await files.file(
        "f1.txt",
        connector_external_item_id=await files.item("p2", "OPS-9: Old", issue_key="OPS-9"),
    )
    foreign = await files.file("Handbook.pdf", org=1, source="https://w.example/p1")
    note = await files.file("n.txt", "See “Handbook” and OPS-9 at https://w.example/p1 now.")
    await files.sync(note)
    targets = {end for _kind, _start, end in await files.relations("REFERENCES")}
    assert targets == {named.id, linked.id, titled.id}
    assert foreign.id not in targets


async def test_renamed_and_disabled_documents_drop_their_keys(
    files: Files, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = await files.file("Alpha.pdf", "See “Beta Plan”.")
    await files.sync(document)
    count = select(func.count()).select_from(DocumentLinkKey)
    before = await files.session.scalar(count)
    monkeypatch.setattr(settings, "graph_references_enabled", False)
    document.filename = "Gamma.pdf"
    await files.sync(document)
    # The mention keys are gone; the names are kept for the other builders.
    assert (await files.session.scalar(count) or 0) < (before or 0)
