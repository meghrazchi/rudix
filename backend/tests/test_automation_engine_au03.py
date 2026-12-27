"""The automation engine: claim, limits, run, lease, retry, pause, wake (AU-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations import executing, polling, saving, waking
from app.application.automations.pausing import pause
from app.application.automations.planning import EXECUTE_TASK, claim_due, hand_out_and_publish
from app.application.automations.polling import poll
from app.application.automations.saving import DELIVER_TASK
from app.application.automations.spending import Spending
from app.application.automations.waking import DOCUMENTS, WAKE_TASK, request_wake, wake
from app.application.chat.pipeline.errors import ChatPipelineError
from app.core.config import settings
from app.domains.automations.errors import AutomationError, RunFailed
from app.domains.automations.recipes import registry
from app.domains.automations.recipes.base import Outcome, SeenUpdate
from app.domains.automations.services.budget import lock_organization
from app.models.automation import Automation, AutomationRun, AutomationSeenDocument
from app.models.automation_result import (
    AutomationResult,
    AutomationResultPart,
    AutomationResultSource,
)
from app.models.document import Document
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from tests.automation_support import (
    NOW,
    Broker,
    FakeRecipe,
    World,
    add_automation,
    add_document,
    add_run,
    add_user,
    fresh,
    make_world,
    outbox_rows,
    same_session,
    text_part,
)

pytest_plugins = ["tests.automation_support"]
pytestmark = [pytest.mark.both_dialects, pytest.mark.usefixtures("broker", "fake_recipe")]

EVENT = {
    "recipe_key": "fake",
    "trigger_type": "event",
    "cron": None,
    "schedule": {"kind": "on_change", "at_most": "daily"},
}


async def _automation(world: World, **values: Any) -> Automation:
    return await add_automation(world, **{"recipe_key": "fake"} | values)


async def _runs(session: AsyncSession, automation: Automation) -> list[AutomationRun]:
    rows = await session.execute(
        select(AutomationRun)
        .where(AutomationRun.automation_id == automation.id)
        .order_by(AutomationRun.created_at, AutomationRun.planned_for)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _execute(world: World, run: AutomationRun) -> str:
    return await executing.execute(
        run_id=run.id,
        organization_id=world.organization_id,
        session_factory=same_session(world.session),
    )


async def _poll(world: World, now: datetime = NOW) -> dict[str, int]:
    return await poll(now=now, session_factory=same_session(world.session))


async def _count(session: AsyncSession, model: Any) -> int:
    return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


# --- claim and hand out -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_due_time_makes_one_run_and_a_second_poll_makes_none(
    db_session: AsyncSession, broker: Broker
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)

    first = await _poll(world)
    second = await _poll(world)

    assert (first["claimed"], first["sent"], first["errors"]) == (1, 1, 0)
    assert (second["due"], second["sent"]) == (0, 0)
    [run] = await _runs(db_session, automation)
    assert broker.sent == [
        (EXECUTE_TASK, {"run_id": str(run.id), "organization_id": str(world.organization_id)})
    ]
    # Monday 08:00 of the next week.
    assert (await fresh(db_session, automation)).next_run_at.replace(tzinfo=UTC) == datetime(
        2027, 1, 4, 8, tzinfo=UTC
    )
    assert await claim_due(
        db_session,
        organization_id=world.organization_id,
        automation_id=automation.id,
        now=NOW,
    ) == ("not_due")


@pytest.mark.asyncio
async def test_a_message_that_was_lost_is_sent_again(
    db_session: AsyncSession, broker: Broker
) -> None:
    world = await make_world(db_session)
    await _automation(world)
    await _poll(world)
    assert (await _poll(world, NOW + timedelta(minutes=4)))["sent"] == 0
    assert (await _poll(world, NOW + timedelta(minutes=6)))["sent"] == 1
    assert broker.names() == [EXECUTE_TASK, EXECUTE_TASK]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("values", "outcome"),
    [
        ({"status": "paused", "pause_reason": "failing", "next_run_at": None}, "not_due"),
        ({"next_run_at": NOW + timedelta(minutes=1)}, "not_due"),
        ({"recipe_key": "retired"}, "stopped"),
        ({"next_run_at": NOW - timedelta(hours=30)}, "missed"),
        ({"ends_at": NOW - timedelta(hours=1)}, "ended"),
    ],
)
async def test_what_a_poll_does_not_start(
    db_session: AsyncSession, values: dict[str, Any], outcome: str
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, **values)
    assert (
        await claim_due(
            db_session,
            organization_id=world.organization_id,
            automation_id=automation.id,
            now=NOW,
        )
        == outcome
    )
    runs = await _runs(db_session, automation)
    assert [(run.status, run.outcome_code) for run in runs] == (
        [("skipped", "missed")] if outcome == "missed" else []
    )
    if outcome == "ended":
        assert (await fresh(db_session, automation)).pause_reason == "ended"


@pytest.mark.asyncio
async def test_a_recipe_that_shows_the_present_state_is_caught_up(
    db_session: AsyncSession, fake_recipe: FakeRecipe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "_RECIPES", {"fake": fake_recipe.as_recipe(catch_up=True)})
    world = await make_world(db_session)
    automation = await _automation(world, next_run_at=NOW - timedelta(hours=30))
    await _poll(world)
    [run] = await _runs(db_session, automation)
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),))
    await _execute(world, run)
    [result] = (await db_session.execute(select(AutomationResult))).scalars().all()
    assert result.late


@pytest.mark.asyncio
@pytest.mark.parametrize("trigger", ["schedule", "event"])
async def test_a_time_during_a_run_does_not_start_a_second_one(
    db_session: AsyncSession, trigger: str
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, **(EVENT if trigger == "event" else {}))
    await add_run(world, automation, status="running", lease_owner="x", tick_key="old")
    code = await claim_due(
        db_session,
        organization_id=world.organization_id,
        automation_id=automation.id,
        now=NOW,
    )
    assert code == "previous_active"
    codes = [run.outcome_code for run in await _runs(db_session, automation)]
    if trigger == "event":  # looks again in a few minutes; the change is not forgotten
        assert codes == [None]
        due = (await fresh(db_session, automation)).next_run_at
        assert due.replace(tzinfo=UTC) == NOW + timedelta(minutes=5)
    else:
        assert "previous_active" in codes


@pytest.mark.asyncio
async def test_a_changed_time_loses_the_claim(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)

    async def nothing(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr("app.application.automations.planning.automations.patch", nothing)
    assert (
        await claim_due(
            db_session,
            organization_id=world.organization_id,
            automation_id=automation.id,
            now=NOW,
        )
        == "not_due"
    )


@pytest.mark.asyncio
async def test_two_runs_per_organization_and_one_per_person(
    db_session: AsyncSession, broker: Broker
) -> None:
    world = await make_world(db_session, "owner", "member", "viewer")
    for owner in ("member", "member", "owner", "viewer"):
        await add_run(world, await _automation(world, owner=owner), retry_at=NOW)
    sent = await hand_out_and_publish(db_session, organization_id=world.organization_id, now=NOW)
    assert sent == 2
    ids = {kwargs["run_id"] for _, kwargs in broker.sent}
    owners = await db_session.execute(
        select(Automation.owner_id)
        .join(AutomationRun, AutomationRun.automation_id == Automation.id)
        .where(
            AutomationRun.id.in_(
                [run.id for run in await _all_runs(db_session) if str(run.id) in ids]
            )
        )
    )
    assert len(set(owners.scalars().all())) == 2


async def _all_runs(session: AsyncSession) -> list[AutomationRun]:
    return list((await session.execute(select(AutomationRun))).scalars().all())


@pytest.mark.asyncio
async def test_a_full_organization_waits(db_session: AsyncSession, broker: Broker) -> None:
    world = await make_world(db_session, "owner", "member", "viewer")
    for owner in ("member", "owner"):
        await add_run(
            world, await _automation(world, owner=owner), status="running", lease_owner=owner
        )
    waiting = await add_run(world, await _automation(world, owner="viewer"), retry_at=NOW)
    assert not await hand_out_and_publish(
        db_session, organization_id=world.organization_id, now=NOW
    )
    # Also when its message was already on the way.
    assert await _execute(world, waiting) == "not_started"
    waiting = await fresh(db_session, waiting)
    assert (waiting.status, waiting.attempt) == ("queued", 0)
    assert broker.sent == []


@pytest.mark.asyncio
async def test_one_broken_organization_does_not_stop_the_poll(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    await _automation(world)

    async def broken(*_: Any, **__: Any) -> str:
        raise RuntimeError("database")

    monkeypatch.setattr(polling, "claim_due", broken)
    counts = await _poll(world)
    assert (counts["due"], counts["errors"], counts["claimed"]) == (1, 1, 0)


@pytest.mark.asyncio
async def test_the_operator_switch_stops_the_poll(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    await _automation(world)
    monkeypatch.setattr(settings, "automations_paused", True)
    assert (await _poll(world))["due"] == 0


# --- run ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_run_saves_result_memory_and_message_once(
    db_session: AsyncSession, broker: Broker, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    document = await add_document(world)
    automation = await _automation(world)
    run = await add_run(world, automation, retry_at=NOW)
    fake_recipe.outcome = Outcome(
        news=True,
        parts=(text_part(document), text_part()),
        counts={"new": 1},
        documents_checked=3,
        documents_changed=1,
        fingerprint="f1",
        memory={"basis": "b"},
        seen=SeenUpdate({document.id: "m1", uuid4(): "deleted meanwhile"}),
    )

    assert await _execute(world, run) == "news"
    assert await _execute(world, run) == "not_started"  # the message came twice

    run, automation = await fresh(db_session, run), await fresh(db_session, automation)
    assert (run.status, run.outcome_code, run.attempt) == ("finished", "news", 1)
    assert (run.lease_owner, run.documents_checked) == (None, 3)
    assert (automation.last_fingerprint, automation.memory) == ("f1", {"basis": "b"})
    assert automation.last_outcome_code == "news"
    [result] = (await db_session.execute(select(AutomationResult))).scalars().all()
    assert result.summary_counts == {"new": 1, "documents_checked": 3}
    assert (result.kind, result.owner_id, result.late) == ("news", automation.owner_id, False)
    parts = (
        (await db_session.execute(select(AutomationResultPart).order_by("position")))
        .scalars()
        .all()
    )
    assert [part.source_count for part in parts] == [1, 0]
    assert await _count(db_session, AutomationResultSource) == 1
    seen = (await db_session.execute(select(AutomationSeenDocument))).scalars().all()
    assert [(row.document_id, row.marker) for row in seen] == [(document.id, "m1")]
    assert broker.names() == [DELIVER_TASK]
    assert fake_recipe.contexts[0].since is None


@pytest.mark.asyncio
async def test_the_next_run_gets_what_was_remembered_and_writes_the_difference(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    kept, gone = await add_document(world), await add_document(world, "b.pdf")
    automation = await _automation(world)
    for marker, documents in (("1", (kept, gone)), ("2", (kept,))):
        fake_recipe.outcome = Outcome(
            news=False,
            fingerprint=marker,
            memory={"n": marker},
            seen=SeenUpdate({document.id: marker for document in documents}),
        )
        run = await add_run(world, automation, retry_at=NOW)
        assert await _execute(world, run) == "nothing_new"
    context = fake_recipe.contexts[-1]
    assert (context.memory, context.last_fingerprint, context.since) == ({"n": "1"}, "1", NOW)
    seen = (await db_session.execute(select(AutomationSeenDocument))).scalars().all()
    assert [(row.document_id, row.marker) for row in seen] == [(kept.id, "2")]


@pytest.mark.asyncio
async def test_a_document_that_was_lost_during_the_run_is_not_saved(
    db_session: AsyncSession, broker: Broker, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    document = await add_document(world)

    async def delete_it(_: Any) -> None:
        row = await db_session.get(Document, document.id)
        assert row is not None
        row.status = "deleted"
        await db_session.commit()

    fake_recipe.before = delete_it
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(document),))
    run = await add_run(world, await _automation(world), retry_at=NOW)
    assert await _execute(world, run) == "nothing_new"
    assert await _count(db_session, AutomationResultPart) == 0
    assert broker.sent == []


@pytest.mark.asyncio
async def test_a_preview_is_kept_apart(
    db_session: AsyncSession, broker: Broker, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    draft = await _automation(world, status="draft", next_run_at=None)
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),), memory={"n": 1})
    run = await add_run(world, draft, kind="preview", retry_at=NOW)
    assert await _execute(world, run) == "news"
    [result] = (await db_session.execute(select(AutomationResult))).scalars().all()
    assert result.kind == "preview"
    assert result.expires_at.replace(tzinfo=UTC) == NOW + timedelta(hours=24)
    assert fake_recipe.contexts[0].preview
    assert broker.sent == []


@pytest.mark.asyncio
async def test_news_of_an_event_automation_keep_their_distance(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, **EVENT | {"next_run_at": NOW + timedelta(minutes=1)})
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),))
    await _execute(world, await add_run(world, automation, kind="event", retry_at=NOW))
    automation = await fresh(db_session, automation)
    assert automation.next_run_at.replace(tzinfo=UTC) == NOW + timedelta(days=1)


@pytest.mark.asyncio
async def test_nothing_new_is_told_when_the_person_wants_it(
    db_session: AsyncSession, broker: Broker
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, notify_when_empty=True)
    await _execute(world, await add_run(world, automation, retry_at=NOW))
    assert broker.names() == [DELIVER_TASK]


async def _turn_off(world: World, what: str, monkeypatch: pytest.MonkeyPatch) -> None:
    session = world.session
    if what == "flag":
        monkeypatch.setattr(settings, "feature_enable_automations", False)
    elif what == "operator":
        monkeypatch.setattr(settings, "automations_paused", True)
    elif what == "recipe":
        monkeypatch.setattr(settings, "automations_disabled_recipes", "other, fake")
    elif what == "admin":
        (await lock_organization(session, organization_id=world.organization_id)).enabled = False
    elif what == "owner":
        world.users["member"].is_active = False
    elif what == "role":
        row = (
            await session.execute(
                select(OrganizationMember).where(
                    OrganizationMember.user_id == world.user_id("member")
                )
            )
        ).scalar_one()
        row.role = "billing_admin"
    elif what == "paused":
        automation = (await session.execute(select(Automation))).scalar_one()
        await pause(session, automation, reason="paused_by_user", now=NOW)
    await session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize(
    ("what", "status", "code"),
    [
        ("flag", "cancelled", "feature_disabled"),
        ("operator", "cancelled", "paused_by_operator"),
        ("recipe", "cancelled", "recipe_disabled"),
        ("admin", "cancelled", "disabled_by_admin"),
        ("owner", "skipped", "owner_not_allowed"),
        ("role", "skipped", "owner_not_allowed"),
        ("paused", "cancelled", "not_active"),
    ],
)
async def test_switches_and_owner_are_checked_before_and_after_the_work(
    db_session: AsyncSession,
    fake_recipe: FakeRecipe,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
    what: str,
    status: str,
    code: str,
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)
    run = await add_run(world, automation, retry_at=NOW)
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),), memory={"n": 1})

    async def turn_off(_: Any) -> None:
        await _turn_off(world, what, monkeypatch)

    if when == "before":
        await turn_off(None)
    else:
        fake_recipe.before = turn_off
    assert await _execute(world, run) == code
    run, automation = await fresh(db_session, run), await fresh(db_session, automation)
    assert (run.status, run.outcome_code, run.lease_owner) == (status, code, None)
    assert await _count(db_session, AutomationResult) == 0
    assert automation.memory in (None, {})
    assert len(fake_recipe.contexts) == (0 if when == "before" else 1)
    if what in ("owner", "role"):
        assert (automation.status, automation.pause_reason) == ("paused", code)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("values", "recipe", "status", "code"),
    [
        ({"recipe_key": "retired"}, {}, "cancelled", "recipe_unknown"),
        ({}, {"roles": frozenset({"admin"})}, "skipped", "recipe_not_allowed"),
        ({"settings": {"unknown": 1}}, {}, "skipped", "settings_invalid"),
    ],
)
async def test_what_can_no_longer_run_stops_with_a_reason(
    db_session: AsyncSession,
    fake_recipe: FakeRecipe,
    monkeypatch: pytest.MonkeyPatch,
    values: dict[str, Any],
    recipe: dict[str, Any],
    status: str,
    code: str,
) -> None:
    monkeypatch.setattr(registry, "_RECIPES", {"fake": fake_recipe.as_recipe(**recipe)})
    world = await make_world(db_session)
    automation = await _automation(world, **values)
    run = await add_run(world, automation, retry_at=NOW)
    assert await _execute(world, run) == code
    assert (await fresh(db_session, run)).status == status
    paused = (await fresh(db_session, automation)).pause_reason
    assert paused == (code if status == "skipped" else None)
    if paused:  # the person is told why
        [notice] = (await db_session.execute(select(Notification))).scalars().all()
        assert notice.title == "Paused: What changed"


# --- failures -----------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code", "again"),
    [
        (RuntimeError("secret text"), "internal_error", True),
        (TimeoutError(), "timeout", True),
        (RunFailed("model_unavailable"), "model_unavailable", True),
        (ChatPipelineError(code="llm_down", status_code=503, message="x"), "llm_down", True),
        (ChatPipelineError(code="bad_scope", status_code=404, message="x"), "bad_scope", False),
    ],
)
async def test_a_failure_is_tried_again_only_when_that_can_help(
    db_session: AsyncSession, fake_recipe: FakeRecipe, error: Exception, code: str, again: bool
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)
    run = await add_run(world, automation, retry_at=NOW)
    fake_recipe.error = error
    assert await _execute(world, run) == code
    run = await fresh(db_session, run)
    assert run.status == ("queued" if again else "failed")
    if again:
        assert timedelta(minutes=5) <= run.retry_at.replace(tzinfo=UTC) - NOW < timedelta(minutes=7)
    assert (await fresh(db_session, automation)).failure_count == (0 if again else 1)


@pytest.mark.asyncio
async def test_wrong_data_of_a_recipe_is_not_tried_again(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    async def wrong(_: Any) -> None:
        registry.get_recipe("fake").settings_model.model_validate({"x": 1})  # type: ignore[union-attr]

    world = await make_world(db_session)
    fake_recipe.before = wrong
    run = await add_run(world, await _automation(world), retry_at=NOW)
    assert await _execute(world, run) == "internal_error"
    assert (await fresh(db_session, run)).status == "failed"


@pytest.mark.asyncio
async def test_three_failed_runs_pause_and_tell_the_owner(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, failure_count=2)
    run = await add_run(world, automation, retry_at=NOW, attempt=2)
    fake_recipe.error = RuntimeError("x")
    await _execute(world, run)
    run, automation = await fresh(db_session, run), await fresh(db_session, automation)
    assert (run.status, run.attempt) == ("failed", 3)
    assert (automation.status, automation.pause_reason) == ("paused", "failing")
    [notice] = (await db_session.execute(select(Notification))).scalars().all()
    assert (notice.event_type, notice.user_id) == ("automation_paused", automation.owner_id)
    assert not await pause(db_session, automation, reason="failing", now=NOW)


@pytest.mark.asyncio
async def test_a_person_who_waits_is_told_at_once(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)
    run = await add_run(world, automation, kind="manual", retry_at=NOW)
    fake_recipe.error = RuntimeError("x")
    await _execute(world, run)
    assert (await fresh(db_session, run)).status == "failed"
    assert (await fresh(db_session, automation)).failure_count == 0


@pytest.mark.asyncio
async def test_an_edit_during_the_run_starts_it_again_with_the_new_settings(
    db_session: AsyncSession, fake_recipe: FakeRecipe
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)
    run = await add_run(world, automation, retry_at=NOW)

    async def edit(_: Any) -> None:
        (await fresh(db_session, automation)).revision += 1
        await db_session.commit()

    fake_recipe.before = edit
    assert await _execute(world, run) == "edited"
    run = await fresh(db_session, run)
    assert (run.status, run.retry_at is not None) == ("queued", True)
    fake_recipe.before = None
    assert await _execute(world, run) == "nothing_new"
    assert (await fresh(db_session, run)).revision == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [None, RuntimeError("x")])
async def test_a_worker_without_its_lease_writes_nothing(
    db_session: AsyncSession, fake_recipe: FakeRecipe, error: Exception | None
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world)
    run = await add_run(world, automation, retry_at=NOW)

    async def taken_over(_: Any) -> None:
        (await fresh(db_session, run)).lease_owner = "another worker"
        await db_session.commit()

    fake_recipe.before, fake_recipe.error = taken_over, error
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),))
    assert await _execute(world, run) == "lease_lost"
    run = await fresh(db_session, run)
    assert (run.status, run.lease_owner) == ("running", "another worker")
    assert await _count(db_session, AutomationResult) == 0
    lost = saving.RunEnd(
        run.id,
        world.organization_id,
        "old",
        Spending(world.organization_id, run.id, "old", same_session(db_session)),
    )
    stop = executing.RunStopped("x")
    assert await saving.save_stop(db_session, lost, stop=stop, now=NOW) == "lease_lost"


@pytest.mark.asyncio
async def test_the_lease_can_go_before_the_work_begins(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    run = await add_run(world, await _automation(world), retry_at=NOW)

    async def taken(*_: Any, **__: Any) -> bool:
        return True

    monkeypatch.setattr(executing, "take_lease", taken)
    assert await _execute(world, run) == "lease_lost"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "attempt", "status"),
    [("schedule", 1, "queued"), ("schedule", 3, "failed"), ("preview", 1, "failed")],
)
async def test_a_run_of_a_dead_worker_is_picked_up(
    db_session: AsyncSession, kind: str, attempt: int, status: str
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, next_run_at=NOW + timedelta(days=1))
    run = await add_run(
        world,
        automation,
        kind=kind,
        status="running",
        attempt=attempt,
        lease_owner="dead",
        lease_expires_at=NOW - timedelta(seconds=1),
        cost_reserved_usd=0.25,
    )
    row = await lock_organization(db_session, organization_id=world.organization_id)
    row.budget_month, row.budget_used_usd = "2026-12", 0.25
    await db_session.commit()
    assert (await _poll(world))["lost"] == 1
    run = await fresh(db_session, run)
    assert (run.status, run.outcome_code, run.lease_owner) == (status, "worker_lost", None)
    # Nobody knows what it spent, so all of it counts.
    assert (run.cost_usd, run.cost_reserved_usd) == (0.25, 0)
    row = await lock_organization(db_session, organization_id=world.organization_id)
    assert row.budget_used_usd == pytest.approx(0.25)


# --- wake ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_many_changes_in_a_window_are_one_wake(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    await _automation(world, **EVENT | {"next_run_at": NOW + timedelta(days=1)})
    asked = [
        await request_wake(
            db_session,
            organization_id=world.organization_id,
            reason=DOCUMENTS,
            now=NOW + timedelta(seconds=second),
        )
        for second in range(3)
    ]
    await db_session.commit()
    assert asked == [True, False, False]
    [row] = await outbox_rows(db_session, WAKE_TASK)
    assert row.available_at.replace(tzinfo=UTC) == NOW + timedelta(minutes=10)


@pytest.mark.asyncio
async def test_no_wake_without_an_automation_or_with_the_switch_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session)
    ask = {"organization_id": world.organization_id}
    assert not await request_wake(db_session, **ask, reason=DOCUMENTS)
    await _automation(world, **EVENT)
    assert not await request_wake(db_session, **ask, reason="sources")
    monkeypatch.setattr(settings, "feature_enable_automations", False)
    assert not await request_wake(db_session, **ask, reason=DOCUMENTS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({}, NOW),
        ({"last_run_at": NOW - timedelta(minutes=20)}, NOW + timedelta(minutes=40)),
        ({"last_news_at": NOW - timedelta(hours=20)}, NOW + timedelta(hours=4)),
        ({"next_run_at": NOW - timedelta(minutes=1)}, NOW - timedelta(minutes=1)),
    ],
)
async def test_a_wake_only_moves_forward_and_keeps_the_distance(
    db_session: AsyncSession, values: dict[str, Any], expected: datetime
) -> None:
    world = await make_world(db_session)
    automation = await _automation(
        world, **EVENT | {"next_run_at": NOW + timedelta(days=1)} | values
    )
    for _ in range(2):
        moved = await wake(
            organization_id=world.organization_id,
            reason=DOCUMENTS,
            now=NOW,
            session_factory=same_session(db_session),
        )
    assert moved == 0
    automation = await fresh(db_session, automation)
    assert automation.next_run_at.replace(tzinfo=UTC) == expected
    assert waking.SOURCES != DOCUMENTS


@pytest.mark.asyncio
async def test_another_organization_cannot_be_reached(db_session: AsyncSession) -> None:
    world, other = await make_world(db_session), await make_world(db_session)
    run = await add_run(world, await _automation(world), retry_at=NOW)
    other.session = db_session
    assert await _execute(other, run) == "not_started"
    await add_user(other, "admin")
    assert AutomationError("x", "y").details == {}
