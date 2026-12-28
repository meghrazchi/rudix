"""A1 repeat a question, A4 dates coming up, A5 source problems (AU-06)."""

from __future__ import annotations

import ast
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

import app.domains.automations as domain
from app.core.config import settings
from app.domains.automations.errors import RunStopped
from app.domains.automations.recipes import registry
from app.domains.automations.recipes.base import Answer, Citation
from app.domains.automations.recipes.dates_ahead import DATES_AHEAD
from app.domains.automations.recipes.registry import all_recipes, get_recipe, is_disabled, register
from app.domains.automations.recipes.repeat_question import (
    REPEAT_QUESTION,
    RepeatQuestionSettings,
    is_relative,
)
from app.domains.automations.recipes.source_problems import (
    SOURCE_PROBLEMS,
    SourceProblemsSettings,
)
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.metadata import DocumentMetadata, MetadataField
from tests.automation_support import (
    NOW,
    FakeTools,
    add_automation,
    add_connection,
    add_document,
    add_sync_run,
    add_synced_document,
    change_document,
    contents,
    deny,
    make_world,
    run_recipe,
)

pytestmark = pytest.mark.both_dialects
WEEK = timedelta(days=7)
QUESTION = "Which approval does travel need?"


def _answer(document: Document, *others: Document, text: str = "Approval [1]") -> Answer:
    citation = Citation(1, document.id, None, document.filename, 1, "needs approval")
    return Answer(text, True, (citation,), (document.id, *(other.id for other in others)))


# --- registry -----------------------------------------------------------------------------


def test_the_first_release_has_five_recipes(monkeypatch: pytest.MonkeyPatch) -> None:
    keys = [recipe.key for recipe in all_recipes()]
    assert keys == [
        "weekly_changes",
        "topic_watch",
        "dates_ahead",
        "repeat_question",
        "source_problems",
    ]
    assert [recipe.key for recipe in all_recipes() if not recipe.uses_model] == [
        "dates_ahead",
        "source_problems",
    ]
    for recipe in all_recipes():
        assert recipe.default_schedule.kind in recipe.schedules
        assert get_recipe(recipe.key) is recipe
    with pytest.raises(ValueError, match="duplicate"):
        register(all_recipes()[0])
    monkeypatch.setattr(settings, "automations_disabled_recipes", "dates_ahead")
    assert is_disabled("dates_ahead") and not is_disabled("topic_watch")
    assert registry.get_recipe("nothing") is None


def test_recipes_cannot_send_or_save_anything() -> None:
    """A recipe returns an outcome; sending and writing belong to the engine."""
    forbidden = ("email", "bots", "webhook", "outbox", "notifications", "repositories", "clients")
    folder = Path(str(domain.__file__)).parent / "recipes"
    for path in folder.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                parts = (node.module or "").split(".")
                assert not set(parts) & set(forbidden), f"{path.name} imports {node.module}"
            assert not (
                isinstance(node, ast.Attribute) and node.attr in ("commit", "add", "flush")
            ), f"{path.name} writes"


# --- A1 -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_model_call_while_nothing_changed(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    policy, other = await add_document(world), await add_document(world, "menu.pdf")
    automation, tools = await add_automation(world), FakeTools()
    tools.answer = _answer(policy, other)
    values = {"question": f"  {QUESTION} "}

    first = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert (first.news, first.documents_checked, first.counts) == (True, 2, {"answers": 1})
    [part] = first.parts
    assert part.content["citations"][0]["filename"] == "policy.pdf"
    # Every document the model was given decides who may read the part, cited or not.
    assert [(s.document_id, s.cited) for s in part.sources] == [
        (policy.id, True),
        (other.id, False),
    ]
    assert tools.asked == [(QUESTION, None)]

    second = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert (second.news, second.parts, tools.model_calls) == (False, (), 1)

    # Another document changed: it asks, but the answer rests on the same text.
    await change_document(world, other, indexed_at=NOW)
    third = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert (third.news, tools.model_calls) == (False, 2)

    await change_document(world, policy, indexed_at=NOW)
    fourth = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert (fourth.news, tools.model_calls) == (True, 3)


@pytest.mark.asyncio
async def test_not_found_is_said_once_and_never_guessed(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    document = await add_document(world)
    automation, tools = await add_automation(world), FakeTools()
    values = {"question": QUESTION}
    outcome = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert outcome.news
    assert contents(outcome, role="notice") == [{"role": "notice", "code": "not_found"}]
    await change_document(world, document, indexed_at=NOW)
    assert not (await run_recipe(world, REPEAT_QUESTION, values, automation, tools)).news


@pytest.mark.asyncio
async def test_a_question_about_this_week_is_new_every_week(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    document = await add_document(world)
    automation, tools = await add_automation(world), FakeTools()
    tools.answer = _answer(document)
    values = {"question": "What is due this week?"}
    for now, news in ((NOW, True), (NOW + timedelta(days=2), False), (NOW + WEEK, True)):
        outcome = await run_recipe(world, REPEAT_QUESTION, values, automation, tools, now=now)
        assert outcome.news is news
    assert [question for question, _ in tools.asked] == [
        "What is due this week? (Today is 2026-12-28.)",
        "What is due this week? (Today is 2027-01-04.)",
    ]


@pytest.mark.asyncio
async def test_a_very_large_place_is_asked_each_time(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_max_seen_documents", 1)
    world = await make_world(db_session)
    document = await add_document(world)
    await add_document(world, "b.pdf")
    automation, tools = await add_automation(world), FakeTools()
    tools.answer = _answer(document)
    values = {"question": QUESTION}
    assert (await run_recipe(world, REPEAT_QUESTION, values, automation, tools)).news
    again = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
    assert (again.news, again.fingerprint, tools.model_calls) == (False, None, 2)


@pytest.mark.parametrize(
    ("question", "relative"),
    [
        ("Which contracts end in the next 3 months?", True),
        ("Welche Verträge enden nächste Woche?", True),
        ("Quels contrats finissent le mois prochain ?", True),
        ("¿Qué contratos terminan esta semana?", True),
        ("کدام قراردادها این هفته تمام می‌شوند؟", True),
        ("ما العقود التي تنتهي هذا الشهر؟", True),
        ("Who approves travel above 500 EUR?", False),
    ],
)
def test_words_that_mean_something_else_next_week(question: str, relative: bool) -> None:
    assert is_relative(question) is relative


def test_a_question_needs_words() -> None:
    with pytest.raises(ValidationError):
        RepeatQuestionSettings(question="   a   ")
    with pytest.raises(ValidationError):
        RepeatQuestionSettings.model_validate({"question": QUESTION, "recipients": ["x"]})


# --- the chosen place ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_place_narrows_and_never_adds(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    inside, outside = await add_document(world, "in.pdf"), await add_document(world, "out.pdf")
    hidden = await add_document(world, "hidden.pdf")
    await deny(world, hidden, world.users["member"])
    collection = Collection(
        organization_id=world.organization_id,
        name="Contracts",
        owner_id=world.user_id("owner"),
    )
    db_session.add(collection)
    await db_session.flush()
    for document in (inside, hidden):
        db_session.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    await db_session.commit()
    connection = await add_connection(world)
    synced = await add_synced_document(world, connection, "drive.pdf")
    automation, tools = await add_automation(world), FakeTools()
    for place, checked in (
        ({"mode": "all"}, 3),
        ({"mode": "collections", "collection_ids": [str(collection.id)]}, 1),
        ({"mode": "connections", "connection_ids": [str(connection.id)]}, 1),
        ({"mode": "documents", "document_ids": [str(outside.id), str(hidden.id)]}, 1),
    ):
        values = {"question": QUESTION, "scope": place}
        outcome = await run_recipe(world, REPEAT_QUESTION, values, automation, tools)
        assert outcome.documents_checked == checked, place
    assert synced.connector_external_item_id is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["collections", "connections", "documents"])
async def test_a_place_that_is_gone_pauses_with_the_reason(
    db_session: AsyncSession, mode: str
) -> None:
    world = await make_world(db_session)
    connection = await add_connection(world, status="revoked")
    chosen = str(connection.id) if mode == "connections" else str(uuid4())
    scope = {"mode": mode, f"{mode.removesuffix('s')}_ids": [chosen]}
    with pytest.raises(RunStopped) as stop:
        await run_recipe(
            world,
            REPEAT_QUESTION,
            {"question": QUESTION, "scope": scope},
            await add_automation(world),
            FakeTools(),
        )
    assert stop.value.pause
    assert stop.value.code == ("place_not_readable" if mode == "documents" else "source_removed")


@pytest.mark.asyncio
async def test_a_chosen_document_that_is_indexed_again_is_not_lost(
    db_session: AsyncSession,
) -> None:
    world = await make_world(db_session)
    document = await add_document(world, status="processing")
    scope = {"mode": "documents", "document_ids": [str(document.id)]}
    values = {"question": QUESTION, "scope": scope}
    outcome = await run_recipe(
        world, REPEAT_QUESTION, values, await add_automation(world), FakeTools()
    )
    assert outcome.documents_checked == 0


# --- A4 -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dates_are_told_when_they_come_near_and_again_when_they_are_close(
    db_session: AsyncSession,
) -> None:
    world = await make_world(db_session)
    today = NOW.date()
    owner = world.users["owner"]
    contract = await add_document(
        world,
        "contract.pdf",
        expiry_date=today + timedelta(days=20),
        review_owner_id=owner.id,
    )
    await add_document(world, "policy.pdf", review_date=today, review_due_date=today)
    await add_document(world, "old.pdf", expiry_date=today - timedelta(days=60))
    await add_document(world, "none.pdf")
    secret = await add_document(world, "secret.pdf", expiry_date=today)
    await deny(world, secret, world.users["member"])
    automation, tools = await add_automation(world), FakeTools()

    first = await run_recipe(world, DATES_AHEAD, {}, automation, tools)
    rows = contents(first, group="dates")
    assert [(row["title"], row["kind"], row["days_left"], row["is_new"]) for row in rows] == [
        ("policy.pdf", "review", 0, True),
        ("contract.pdf", "expiry", 20, True),
    ]
    assert rows[1]["owner"] == owner.email
    assert contents(first, name="without_date") == [{"name": "without_date", "value": 1}]
    assert first.counts == {"dates": 2, "new": 2, "without_date": 1}

    again = await run_recipe(world, DATES_AHEAD, {}, automation, tools)
    assert not again.news

    close = await run_recipe(
        world, DATES_AHEAD, {}, automation, tools, now=NOW + timedelta(days=14)
    )
    assert [row["is_new"] for row in contents(close, group="dates")] == [True]
    assert not (
        await run_recipe(world, DATES_AHEAD, {}, automation, tools, now=NOW + timedelta(days=15))
    ).news
    assert tools.model_calls == 0
    assert contract.expiry_date == today + timedelta(days=20)


@pytest.mark.asyncio
async def test_date_fields_of_the_organization_count_too(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    documents = [await add_document(world, f"{name}.pdf") for name in "abc"]
    field = MetadataField(
        organization_id=world.organization_id,
        name="renewal",
        display_name="Renewal",
        field_type="date",
    )
    db_session.add(field)
    await db_session.flush()
    for document, value in zip(
        documents, ("2027-01-10", "2027-01-05T00:00:00", "soon"), strict=True
    ):
        db_session.add(
            DocumentMetadata(
                organization_id=world.organization_id,
                document_id=document.id,
                field_id=field.id,
                value_text=value,
            )
        )
    await db_session.commit()
    automation, tools = await add_automation(world), FakeTools()
    monkeypatch.setattr(settings, "automation_max_list_items", 1)
    outcome = await run_recipe(world, DATES_AHEAD, {}, automation, tools)
    [row] = contents(outcome, group="dates")
    assert (row["title"], row["kind"], row["label"]) == ("b.pdf", "field", "Renewal")
    assert row["date"] == date(2027, 1, 5).isoformat()
    assert contents(outcome, name="more") == [{"name": "more", "value": 1}]
    assert outcome.counts["without_date"] == 1

    fixed = await run_recipe(world, DATES_AHEAD, {"dates": ["expiry"]}, automation, tools)
    assert contents(fixed, group="dates") == []


# --- A5 -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_problem_is_told_once_until_it_is_solved(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    drive = await add_connection(world, "Drive")
    broken = await add_connection(world, "Wiki", status="error")
    await add_connection(world, "Off", status="disabled")
    hour = timedelta(hours=1)
    await add_sync_run(world, drive, "completed", completed_at=NOW - 5 * hour)
    await add_sync_run(world, drive, "failed", completed_at=NOW - 4 * hour, code="auth_error")
    await add_sync_run(world, drive, "failed", completed_at=NOW - hour, code="auth_error")
    await add_sync_run(world, drive, "queued", completed_at=None)
    automation, tools = await add_automation(world, owner="owner"), FakeTools()

    async def look(**options: Any) -> Any:
        return await run_recipe(
            world, SOURCE_PROBLEMS, {}, automation, tools, owner="owner", **options
        )

    first = await look()
    assert first.documents_checked == 2
    told = [(p["name"], p["problem"], p["is_new"]) for p in contents(first)]
    assert told == [("Drive", "sign_in_needed", True), ("Wiki", "connection_error", True)]
    assert contents(first)[0]["since"] == (NOW - 4 * hour).isoformat()
    assert "secret" not in str(first)
    assert not (await look()).news

    await add_sync_run(world, drive, "completed", completed_at=NOW)
    solved = await look()
    assert (solved.news, [p["name"] for p in contents(solved)]) == (False, ["Wiki"])
    await add_sync_run(world, drive, "failed", completed_at=NOW + hour, code="something new")
    again = await look(now=NOW + 2 * hour)
    assert [(p["problem"], p["is_new"]) for p in contents(again)] == [
        ("sync_failed", True),
        ("connection_error", False),
    ]
    assert tools.model_calls == 0
    assert broken.status == "error"


@pytest.mark.asyncio
async def test_a_problem_that_passes_by_itself_is_told_when_it_lasts(
    db_session: AsyncSession,
) -> None:
    world = await make_world(db_session)
    drive, other = await add_connection(world), await add_connection(world, "Other")
    await add_sync_run(world, drive, "failed", completed_at=NOW, code="rate_limit")
    await add_sync_run(world, other, "failed", completed_at=NOW, code="sync_error")
    automation = await add_automation(world, owner="owner")
    values = {"scope": {"mode": "connections", "connection_ids": [str(drive.id)]}}
    options: dict[str, Any] = {"owner": "owner"}
    early = await run_recipe(world, SOURCE_PROBLEMS, values, automation, FakeTools(), **options)
    assert early.parts == ()
    late = await run_recipe(
        world,
        SOURCE_PROBLEMS,
        values,
        automation,
        FakeTools(),
        now=NOW + timedelta(days=1),
        **options,
    )
    assert [p["problem"] for p in contents(late)] == ["too_many_requests"]


def test_source_problems_are_for_admins_and_about_connections() -> None:
    assert SOURCE_PROBLEMS.allows("admin") and SOURCE_PROBLEMS.allows("owner")
    assert not SOURCE_PROBLEMS.allows("member")
    with pytest.raises(ValidationError):
        SourceProblemsSettings.model_validate(
            {"scope": {"mode": "collections", "collection_ids": [str(uuid4())]}}
        )
