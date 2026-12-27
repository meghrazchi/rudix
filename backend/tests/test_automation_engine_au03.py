"""The automation engine: claim, limits, and wake (AU-03)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations import executing, polling, waking
from app.application.automations.planning import EXECUTE_TASK, claim_due, hand_out_and_publish
from app.application.automations.polling import poll
from app.application.automations.waking import DOCUMENTS, WAKE_TASK, request_wake, wake
from app.core.config import settings
from app.domains.automations.errors import AutomationError
from app.domains.automations.recipes import registry
from app.domains.automations.recipes.base import Outcome
from app.domains.automations.services.times import aware
from app.models.automation import Automation, AutomationRun
from app.models.automation_result import (
    AutomationResult,
)
from tests.automation_support import (
    NOW,
    Broker,
    FakeRecipe,
    World,
    add_automation,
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


@pytest.mark.asyncio
async def test_an_event_automation_is_also_looked_at_without_an_event(
    db_session: AsyncSession,
) -> None:
    world = await make_world(db_session)
    automation = await _automation(world, **EVENT)
    assert (await _poll(world))["claimed"] == 1
    [run] = await _runs(db_session, automation)
    assert (run.kind, run.planned_for is not None) == ("event", True)
    row = await fresh(db_session, automation)
    assert aware(row.next_run_at) == NOW + timedelta(hours=24)
