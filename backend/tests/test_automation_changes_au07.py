"""The change list, A2 what changed, A3 a topic (AU-07)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.automations.errors import CostLimit, LeaseLost, RunStopped
from app.domains.automations.recipes.base import Answer, Outcome, Passage
from app.domains.automations.recipes.topic_watch import (
    TOPIC_WATCH,
    TopicSettings,
    contains,
    quote,
    topic_words,
)
from app.domains.automations.recipes.weekly_changes import WEEKLY_CHANGES
from app.domains.documents.services.version_service import create_document_version
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentVersionChangeReason
from tests.automation_support import (
    NOW,
    FakeTools,
    World,
    add_automation,
    add_connection,
    add_document,
    add_synced_document,
    change_document,
    contents,
    deny,
    fresh,
    make_world,
    run_recipe,
)

pytestmark = pytest.mark.both_dialects
DAY = timedelta(days=1)


def _titles(outcome: Outcome, group: str) -> list[str]:
    return [content["title"] for content in contents(outcome, group=group)]


async def _set(session: AsyncSession, row: Any, **values: Any) -> None:
    row = await fresh(session, row)
    for name, value in values.items():
        setattr(row, name, value)
    await session.commit()


# --- the change list ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_list_says_exactly_what_happened(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    member = world.users["member"]
    old = await add_document(world, "old.pdf")
    changed = await add_document(world, "changed.pdf")
    renamed = await add_document(world, "renamed.pdf")
    deleted = await add_document(world, "deleted.pdf")
    withdrawn = await add_document(world, "withdrawn.pdf")
    failed = await add_document(world, "failed.pdf")
    shared = await add_document(world, "shared.pdf")
    await deny(world, shared, member)
    await add_document(world, "recent.pdf", indexed_at=NOW - 2 * DAY)
    updated = await add_document(world, "updated.pdf")
    await change_document(world, updated, indexed_at=NOW - 3 * DAY)
    unknown_time = await add_document(world, "before.pdf", indexed_at=None)
    drive = await add_connection(world)
    synced = await add_synced_document(world, drive, "synced.pdf")
    automation, tools = await add_automation(world), FakeTools()

    first = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
    # The first run looks back seven days and remembers everything.
    assert _titles(first, "new") == ["recent.pdf"]
    assert _titles(first, "changed") == ["updated.pdf"]
    assert first.documents_checked == 10

    later = NOW + 7 * DAY
    await change_document(world, changed, indexed_at=NOW + DAY)
    await _set(db_session, renamed, filename="new-name.pdf")
    row = await fresh(db_session, renamed)
    version = await create_document_version(
        db_session, document=row, change_reason=DocumentVersionChangeReason.reindex
    )
    version.indexed_at = NOW + DAY
    await _set(db_session, deleted, status="deleted")
    await _set(db_session, failed, status="failed")
    await deny(world, withdrawn, member)
    await _set(db_session, drive, status="error")
    rows = await db_session.execute(
        ResourceAccessDeny.__table__.delete().where(
            ResourceAccessDeny.resource_id == str(shared.id)
        )
    )
    assert rows.rowcount == 1
    await add_document(world, "new.pdf", indexed_at=NOW + 2 * DAY)

    second = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools, now=later)
    assert _titles(second, "new") == ["new.pdf"]
    assert _titles(second, "changed") == ["changed.pdf"]
    assert _titles(second, "gained") == ["shared.pdf"]
    # Deleted or withdrawn documents are a number, never a title. A failed one and those of a
    # connection with a problem come back and are not removed.
    assert contents(second, name="removed") == [{"name": "removed", "value": 2}]
    assert second.counts == {"new": 1, "changed": 1, "gained": 1, "removed": 2}
    assert "withdrawn" not in str(second.parts) and "deleted" not in str(second.parts)

    await _set(db_session, drive, status="active")
    await _set(db_session, failed, status="indexed")
    third = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools, now=later + 7 * DAY)
    assert (third.news, third.parts) == (False, ())
    assert old.id and unknown_time.id and synced.id


@pytest.mark.asyncio
async def test_a_place_with_very_many_documents_uses_times(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_max_seen_documents", 2)
    world = await make_world(db_session)
    documents = [await add_document(world, f"{name}.pdf") for name in "abc"]
    edge = await add_document(world, "edge.pdf", indexed_at=NOW - timedelta(minutes=30))
    automation, tools = await add_automation(world), FakeTools()
    first = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
    assert _titles(first, "new") == ["edge.pdf"]
    assert contents(first, code="removed_not_counted")

    await change_document(world, documents[0], indexed_at=NOW + DAY)
    row = await fresh(db_session, documents[1])
    version = await create_document_version(
        db_session, document=row, change_reason=DocumentVersionChangeReason.reindex
    )
    version.indexed_at = NOW + DAY  # the same text again
    await db_session.commit()
    second = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools, now=NOW + 7 * DAY)
    # "edge" is inside the overlap of one hour and was told already.
    assert (_titles(second, "new"), _titles(second, "changed")) == ([], ["a.pdf"])
    assert second.seen is None and edge.id


# --- A2 -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_short_summary_stands_on_top_and_names_its_documents(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_max_list_items", 2)
    monkeypatch.setattr(settings, "automation_summary_max_passages", 2)
    world = await make_world(db_session)
    drive = await add_connection(world, "Team Drive")
    synced = await add_synced_document(world, drive, "c.pdf", indexed_at=NOW - DAY)
    uploaded = await add_document(world, "b.pdf", indexed_at=NOW - 2 * DAY)
    await add_document(world, "a.pdf", indexed_at=NOW - 3 * DAY)
    automation, tools = await add_automation(world), FakeTools()
    tools.answer = Answer("Two contracts [1]", True, (), (synced.id, uploaded.id))
    outcome = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
    assert outcome.parts[0].content["role"] == "summary"
    assert {s.document_id for s in outcome.parts[0].sources} == {synced.id, uploaded.id}
    rows = contents(outcome, group="new")
    assert [(row["title"], row["source"]) for row in rows] == [
        ("c.pdf", "Team Drive"),
        ("b.pdf", None),
    ]
    assert contents(outcome, name="more") == [{"name": "more", "value": 1}]
    [(_, passages)] = tools.asked
    assert passages is not None
    assert [passage.filename for passage in passages] == ["c.pdf", "b.pdf"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code"),
    [
        (RuntimeError("provider"), "summary_failed"),
        (CostLimit(), "summary_no_budget"),
        (RunStopped("budget_reached"), "summary_no_budget"),
        (LeaseLost(), None),
    ],
)
async def test_without_a_summary_the_list_is_still_shown(
    db_session: AsyncSession, error: Exception, code: str | None
) -> None:
    world = await make_world(db_session)
    await add_document(world, indexed_at=NOW - DAY)
    automation, tools = await add_automation(world), FakeTools()
    tools.answer = error
    if code is None:
        with pytest.raises(LeaseLost):
            await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
        return
    outcome = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
    assert outcome.parts[0].content == {"role": "notice", "code": code}
    assert _titles(outcome, "new") == ["policy.pdf"]


@pytest.mark.asyncio
async def test_nothing_to_sum_up_means_no_model_call(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    automation, tools = await add_automation(world), FakeTools()
    outcome = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools)
    assert (outcome.news, tools.model_calls) == (False, 0)
    empty = await add_document(world, "scan.pdf", indexed_at=NOW)
    await db_session.execute(_chunks_of(empty))
    await db_session.commit()
    outcome = await run_recipe(world, WEEKLY_CHANGES, {}, automation, tools, now=NOW + DAY)
    assert (_titles(outcome, "gained") + _titles(outcome, "new"), tools.model_calls) == (
        ["scan.pdf"],
        0,
    )


def _chunks_of(document: Document) -> Any:
    return delete(DocumentChunk).where(DocumentChunk.document_id == document.id)


# --- A3 -----------------------------------------------------------------------------------


async def _topic(
    world: World, tools: FakeTools, topic: str, automation: Any = None, **options: Any
) -> Outcome:
    automation = automation or await add_automation(world)
    return await run_recipe(world, TOPIC_WATCH, {"topic": topic}, automation, tools, **options)


@pytest.mark.asyncio
async def test_words_of_the_topic_are_found_without_a_model(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    at: dict[str, Any] = {"indexed_at": NOW - DAY}
    invoice = await add_document(world, "invoice.pdf", text="The price list of ACME, Berlin.", **at)
    await add_document(world, "Acme contract.pdf", text="Nothing else here.", **at)
    second = DocumentChunk(
        organization_id=world.organization_id,
        document_id=invoice.id,
        chunk_index=1,
        text="Acme again, later in the same file.",
        token_count=8,
        index_version="v1",
        embedding_model="fake-embedding",
    )
    db_session.add(second)
    await db_session.commit()
    hidden = await add_document(world, "secret.pdf", text="Acme secret", **at)
    await deny(world, hidden, world.users["member"])
    await add_document(world, "old.pdf", text="Acme in an old file")
    tools = FakeTools()
    outcome = await _topic(world, tools, "Acme")
    matches = {row["title"]: row["quote"] for row in contents(outcome, group="match")}
    assert matches == {
        "invoice.pdf": "The price list of ACME, Berlin.",
        "Acme contract.pdf": None,
    }
    assert outcome.counts == {"matches": 2, "maybe": 0}
    assert (tools.model_calls, tools.searched) == (0, [])


@pytest.mark.asyncio
async def test_close_matches_are_sorted_and_doubt_is_shown(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    names = ("yes", "no", "maybe", "far")
    documents = {
        name: await add_document(world, f"{name}.pdf", text="Text", indexed_at=NOW - DAY)
        for name in names
    }
    tools = FakeTools()

    def passage(name: str, score: float) -> Passage:
        document = documents[name]
        return Passage(document.id, document.id, document.filename, f"About {name}", 2, score)

    stranger = Passage(world.organization_id, world.organization_id, "x", "x", 1, 0.99)
    tools.found = [
        passage("yes", 0.7),
        passage("yes", 0.9),
        passage("yes", 0.5),
        passage("no", 0.8),
        passage("maybe", 0.6),
        passage("far", 0.1),
        stranger,
    ]
    tools.verdicts = [True, False, None]
    outcome = await _topic(world, tools, "supplier risk")
    assert tools.sorted == [["yes.pdf", "no.pdf", "maybe.pdf"]]
    assert _titles(outcome, "match") == ["yes.pdf"]
    assert _titles(outcome, "maybe") == ["maybe.pdf"]
    tools.found = []
    outcome = await _topic(world, tools, "supplier risk")
    assert (outcome.news, len(tools.sorted)) == (False, 1)


@pytest.mark.asyncio
async def test_what_does_not_fit_is_looked_at_in_the_next_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_max_changed_documents", 1)
    monkeypatch.setattr(settings, "automation_max_list_items", 1)
    world = await make_world(db_session)
    first = await add_document(world, "1.pdf", text="x", indexed_at=NOW - 3 * DAY)
    second = await add_document(world, "2.pdf", text="x", indexed_at=NOW - 2 * DAY)
    for name in ("3", "4"):
        await add_document(world, f"{name}.pdf", text="Acme", indexed_at=NOW - DAY)
    automation, tools = await add_automation(world), FakeTools()
    outcome = await _topic(world, tools, "Acme", automation)
    assert tools.searched == [("Acme", [first.id])]
    assert contents(outcome, name="more") == [{"name": "more", "value": 1}]
    assert contents(outcome, name="not_looked_at") == [{"name": "not_looked_at", "value": 1}]
    outcome = await _topic(world, tools, "Acme", automation, now=NOW + DAY)
    assert tools.searched[1] == ("Acme", [second.id])
    assert not outcome.news

    monkeypatch.setattr(settings, "automation_max_seen_documents", 1)
    assert not (await _topic(world, tools, "Acme", automation, now=NOW + 2 * DAY)).news


def test_the_words_of_a_topic() -> None:
    assert topic_words("Price list of the ACME 2027") == ["price", "list", "acme", "2027"]
    assert topic_words("EU AI") == ["eu", "ai"]
    assert contains("Straße in Köln", topic_words("köln strasse")) is True
    assert not contains("Acmeville", ["acme"])
    text = f"{'before ' * 60}Acme signs{' after' * 60}"
    piece = quote(text, ["acme"])
    assert "Acme signs" in piece and len(piece) <= 300
    assert quote(text, ["missing"]).startswith("before")
    assert quote(f"{'word ' * 80}acme", ["acme"]).endswith("acme")
    for topic in ("  ", "!!!"):
        with pytest.raises(ValidationError):
            TopicSettings(topic=topic)
