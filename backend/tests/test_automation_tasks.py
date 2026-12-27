"""Celery adapters, forgetting a document, budget notices, and usage of a deleted source."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.application.automations.delivering as delivering
import app.application.automations.executing as executing
import app.application.automations.polling as polling
import app.application.automations.retention as retention
import app.application.automations.waking as waking
from app.application.automations.budget_notice import warn_about_budget
from app.application.automations.forgetting import forget_document
from app.application.automations.waking import WAKE_TASK
from app.core.config import settings
from app.domains.automations.services.budget import lock_organization
from app.models.automation_result import AutomationResultPart, AutomationResultSource
from app.models.notification import Notification
from app.workers import automation_tasks as tasks
from app.workers.celery_app import celery_app
from tests.automation_support import (
    NOW,
    add_automation,
    add_document,
    add_result,
    make_world,
    outbox_rows,
)

pytest_plugins = ["tests.automation_support"]
pytestmark = pytest.mark.both_dialects


def test_tasks_hand_over_ids_and_run_in_their_own_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake(name: str) -> Any:
        async def call(**kwargs: Any) -> str:
            calls.append((name, kwargs))
            return name

        return call

    for module, name in (
        (polling, "poll"),
        (executing, "execute"),
        (waking, "wake"),
        (delivering, "deliver"),
        (delivering, "send_email"),
        (retention, "purge"),
    ):
        monkeypatch.setattr(module, name, fake(name))
    one, organization = uuid4(), uuid4()
    texts = (str(one), str(organization))
    assert tasks.poll_automations.run() == "poll"
    assert tasks.execute_automation_run.run(*texts) == "execute"
    assert tasks.wake_automations.run(str(organization), "documents") == "wake"
    assert tasks.deliver_automation_result.run(*texts) == "deliver"
    assert tasks.email_automation_results.run(str(organization), str(one), 7) == "send_email"
    assert tasks.maintain_automations.run() == "purge"
    assert dict(calls) == {
        "poll": {},
        "execute": {"run_id": one, "organization_id": organization},
        "wake": {"organization_id": organization, "reason": "documents"},
        "deliver": {"result_id": one, "organization_id": organization},
        "send_email": {"organization_id": organization, "user_id": one, "window": 7},
        "purge": {},
    }
    for task in (tasks.poll_automations, tasks.execute_automation_run, tasks.wake_automations):
        # Read, not resolved: the router would fill in the queues that other tests compare.
        route = celery_app.conf.task_routes[task.name]
        assert route["queue"] == settings.celery_queue_automations


@pytest.mark.asyncio
@pytest.mark.usefixtures("broker")
async def test_a_deleted_document_takes_its_parts_with_it(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    kept, gone = await add_document(world, "a.pdf"), await add_document(world, "b.pdf")
    automation = await add_automation(
        world,
        recipe_key="topic_watch",
        trigger_type="event",
        cron=None,
        schedule={"kind": "on_change"},
    )
    await add_result(
        world,
        automation,
        parts=[({"text": "both"}, [kept, gone]), ({"text": "kept"}, [kept]), ({"text": "n"}, [])],
    )
    stranger = await make_world(db_session, "owner")
    await forget_document(db_session, organization_id=stranger.organization_id, document_id=gone.id)
    assert len((await db_session.execute(select(AutomationResultPart))).scalars().all()) == 3
    await forget_document(db_session, organization_id=world.organization_id, document_id=gone.id)
    await db_session.commit()
    parts = (await db_session.execute(select(AutomationResultPart))).scalars().all()
    assert sorted(part.content["text"] for part in parts) == ["kept", "n"]
    if db_session.get_bind().dialect.name == "postgresql":  # SQLite cascades nothing
        sources = (await db_session.execute(select(AutomationResultSource))).scalars().all()
        assert [source.document_id for source in sources] == [kept.id]
    assert len(await outbox_rows(db_session, WAKE_TASK)) == 1


@pytest.mark.asyncio
async def test_admins_are_told_twice_a_month_at_most(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_org_monthly_budget_usd", 10)
    world = await make_world(db_session, "owner", "admin", "member")
    row = await lock_organization(db_session, organization_id=world.organization_id)
    row.budget_month, row.budget_used_usd = "2026-12", 7.9
    assert not await warn_about_budget(db_session, row, now=NOW)
    row.budget_used_usd = 8
    assert await warn_about_budget(db_session, row, now=NOW)
    assert not await warn_about_budget(db_session, row, now=NOW)
    assert await warn_about_budget(db_session, row, now=NOW, reached=True)
    assert not await warn_about_budget(db_session, row, now=NOW)
    await db_session.commit()
    notices = (await db_session.execute(select(Notification))).scalars().all()
    assert {notice.user_id for notice in notices} == {
        world.user_id("owner"),
        world.user_id("admin"),
    }
    assert len(notices) == 4
