"""Two workers and two polls at once, on real connections (AU-03, AU-08)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.automations import executing, spending
from app.application.automations.forgetting import forget_document
from app.application.automations.polling import poll, reap
from app.application.automations.spending import Spending
from app.application.automations.waking import DOCUMENTS, WAKE_TASK, request_wake
from app.core.config import settings
from app.domains.automations.errors import RunStopped
from app.domains.automations.recipes.base import Outcome
from app.domains.automations.services.budget import lock_organization
from app.models.automation import AutomationRun
from app.models.automation_result import AutomationResult, AutomationResultPart
from app.models.document import Document
from app.models.organization import Organization
from tests.automation_support import (
    NOW,
    Broker,
    FakeRecipe,
    World,
    add_automation,
    add_document,
    add_run,
    fresh,
    make_world,
    text_part,
)

pytest_plugins = ["tests.automation_support"]
pytestmark = [pytest.mark.requires_postgres, pytest.mark.usefixtures("broker", "fake_recipe")]

Factory = async_sessionmaker[AsyncSession]


@pytest_asyncio.fixture
async def world(pg_session_factory: Factory) -> AsyncIterator[World]:
    async with pg_session_factory() as session:
        made = await make_world(session, "owner", "member", "viewer")
        yield made
        await session.rollback()
        await session.execute(delete(Organization).where(Organization.id == made.organization_id))
        await session.commit()


async def _count(world: World, model: Any) -> int:
    query = select(func.count()).select_from(model)
    query = query.where(model.organization_id == world.organization_id)
    return int((await world.session.execute(query)).scalar_one())


@pytest.mark.asyncio
async def test_four_polls_at_once_make_one_run_per_time(
    world: World, pg_session_factory: Factory, broker: Broker
) -> None:
    for owner in ("owner", "member"):
        await add_automation(world, recipe_key="fake", owner=owner)
    counts = await asyncio.gather(
        *(poll(now=NOW, session_factory=pg_session_factory) for _ in range(4))
    )
    assert sum(count["errors"] for count in counts) == 0
    assert sum(count["claimed"] for count in counts) == 2
    assert await _count(world, AutomationRun) == 2
    assert len(broker.sent) == 2


@pytest.mark.asyncio
async def test_a_message_that_arrives_five_times_makes_one_result(
    world: World, pg_session_factory: Factory, fake_recipe: FakeRecipe
) -> None:
    automation = await add_automation(world, recipe_key="fake")
    run = await add_run(world, automation, retry_at=NOW)
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),))
    codes = await asyncio.gather(
        *(
            executing.execute(
                run_id=run.id,
                organization_id=world.organization_id,
                session_factory=pg_session_factory,
            )
            for _ in range(5)
        )
    )
    assert sorted(codes) == ["news", *["not_started"] * 4]
    assert len(fake_recipe.contexts) == 1
    assert await _count(world, AutomationResult) == 1


@pytest.mark.asyncio
async def test_a_slow_worker_cannot_write_over_the_one_that_took_over(
    world: World,
    pg_session_factory: Factory,
    fake_recipe: FakeRecipe,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    automation = await add_automation(world, recipe_key="fake")
    run = await add_run(world, automation, retry_at=NOW)
    started, go_on = asyncio.Event(), asyncio.Event()

    async def slow(_: Any) -> None:
        if len(fake_recipe.contexts) == 1:
            started.set()
            await go_on.wait()

    fake_recipe.before = slow
    fake_recipe.outcome = Outcome(news=True, parts=(text_part(),))

    async def work() -> str:
        return await executing.execute(
            run_id=run.id, organization_id=world.organization_id, session_factory=pg_session_factory
        )

    first = asyncio.create_task(work())
    await started.wait()
    later = NOW + timedelta(seconds=settings.automation_lease_seconds + 1)
    async with pg_session_factory() as session:
        assert await reap(session, organization_id=world.organization_id, now=later) == 1
    monkeypatch.setattr(executing.clock, "now", lambda: later + timedelta(minutes=10))
    assert await work() == "news"
    go_on.set()
    assert await first == "lease_lost"
    run = await fresh(world.session, run)
    assert (run.status, run.attempt) == ("finished", 2)
    assert await _count(world, AutomationResult) == 1


@pytest.mark.asyncio
async def test_parallel_runs_cannot_pass_the_budget(
    world: World, pg_session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_org_monthly_budget_usd", 1.0)
    monkeypatch.setattr(settings, "automation_run_max_cost_usd", 0.4)
    monkeypatch.setattr(spending, "month_clock", lambda: NOW)
    runs = [
        await add_run(
            world,
            await add_automation(world, recipe_key="fake"),
            status="running",
            lease_owner="me",
        )
        for _ in range(5)
    ]

    async def begin(run: AutomationRun) -> str:
        try:
            await Spending(world.organization_id, run.id, "me", pg_session_factory).begin()
        except RunStopped as exc:
            return exc.code
        return "reserved"

    codes = await asyncio.gather(*(begin(run) for run in runs))
    assert sorted(codes) == ["budget_reached"] * 3 + ["reserved"] * 2
    row = await lock_organization(world.session, organization_id=world.organization_id)
    assert row.budget_used_usd == pytest.approx(0.8)


@pytest.mark.asyncio
async def test_a_deletion_during_the_save_leaves_no_text(
    world: World, pg_session_factory: Factory, fake_recipe: FakeRecipe
) -> None:
    """Whichever comes first, nothing of the document is left afterwards."""
    for _ in range(5):
        document = await add_document(world)
        automation = await add_automation(world, recipe_key="fake")
        run = await add_run(world, automation, retry_at=NOW)
        fake_recipe.outcome = Outcome(news=True, parts=(text_part(document),))
        document_id = document.id

        async def remove(target: Any = document_id) -> None:
            async with pg_session_factory() as session:
                row = await session.get(Document, target)
                assert row is not None
                row.status = "deleted"
                await session.flush()
                await forget_document(
                    session, organization_id=world.organization_id, document_id=target
                )
                await session.commit()

        code, _ = await asyncio.gather(
            executing.execute(
                run_id=run.id,
                organization_id=world.organization_id,
                session_factory=pg_session_factory,
            ),
            remove(),
        )
        assert code in ("news", "nothing_new")
        assert await _count(world, AutomationResultPart) == 0


@pytest.mark.asyncio
async def test_parallel_changes_add_one_wake(world: World, pg_session_factory: Factory) -> None:
    await add_automation(
        world,
        recipe_key="fake",
        trigger_type="event",
        cron=None,
        schedule={"kind": "on_change"},
        next_run_at=NOW + timedelta(days=1),
    )

    async def ask() -> bool:
        async with pg_session_factory() as session:
            added = await request_wake(
                session, organization_id=world.organization_id, reason=DOCUMENTS, now=NOW
            )
            await session.commit()
            return added

    assert sum(await asyncio.gather(*(ask() for _ in range(8)))) == 1
    assert WAKE_TASK == "automations.wake"
