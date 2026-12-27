"""Notice in the app and e-mail, with every check made again (AU-05, AU-11)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.delivering import EMAIL_TASK, SEND_TASK, deliver, send_email
from app.core.config import settings
from app.domains.email.services.template_service import render_email_template
from app.models.automation import Automation, AutomationOrgSettings
from app.models.automation_result import AutomationResult
from app.models.document import Document
from app.models.email import UserNotificationPreference
from app.models.enums import EmailEventType
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from tests.automation_support import (
    NOW,
    Broker,
    World,
    add_automation,
    add_document,
    add_result,
    deny,
    fresh,
    make_world,
    outbox_rows,
    same_session,
)

pytest_plugins = ["tests.automation_support"]
pytestmark = [
    pytest.mark.both_dialects,
    pytest.mark.asyncio,
    pytest.mark.isolation,
    pytest.mark.usefixtures("broker"),
]
MINUTE = timedelta(minutes=1)


async def _deliver(world: World, result: AutomationResult, now: Any = NOW) -> str:
    return await deliver(
        result_id=result.id,
        organization_id=world.organization_id,
        now=now,
        session_factory=same_session(world.session),
    )


async def _notices(world: World) -> list[Notification]:
    rows = await world.session.execute(
        select(Notification)
        .where(Notification.event_type == "automation_result")
        .order_by(Notification.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _result(
    world: World, automation: Automation, document: Document, title: str = "secret title"
) -> AutomationResult:
    return await add_result(world, automation, parts=[({"title": title}, [document])])


async def test_one_notice_without_text_of_documents(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    document, automation = await add_document(world), await add_automation(world, name="Dates")
    result = await _result(world, automation, document)
    assert await _deliver(world, result) == "delivered"
    assert await _deliver(world, result) == "already_done"
    [notice] = await _notices(world)
    assert (notice.title, notice.user_id) == ("New result: Dates", world.user_id("member"))
    assert notice.href == f"/automations?result={result.id}"
    assert notice.message is None
    assert await outbox_rows(db_session, EMAIL_TASK) == []


async def test_results_of_an_hour_are_one_notice(db_session: AsyncSession) -> None:
    world = await make_world(db_session)
    document, automation = await add_document(world), await add_automation(world)
    # Notices get their time from the database, so they are moved to the test clock.
    for number, (minutes, count) in enumerate(((0, 1), (10, 1), (20, 1), (120, 2)), start=1):
        result = await _result(world, automation, document)
        assert await _deliver(world, result, NOW + minutes * MINUTE) == "delivered"
        notices = await _notices(world)
        assert len(notices) == count, number
        if number == 1:
            notices[0].created_at = NOW
            await db_session.commit()
    first, last = await _notices(world)
    titles = {first.title, last.title}
    assert titles == {"3 new results", "New result: What changed"}
    grouped = first if first.title.startswith("3") else last
    assert (grouped.href, grouped.source_id) == ("/automations", "3")
    # A notice the person has read is not changed any more.
    grouped.is_read = True
    await db_session.commit()
    assert await _deliver(world, await _result(world, automation, document)) == "delivered"
    assert (await fresh(db_session, grouped)).source_id == "3"


@pytest.mark.parametrize("case", ["access", "left", "role", "taken over", "switch"])
async def test_what_changed_since_the_run_is_seen(db_session: AsyncSession, case: str) -> None:
    world = await make_world(db_session)
    document, automation = (
        await add_document(world),
        await add_automation(world, email_enabled=True),
    )
    result = await _result(world, automation, document)
    member = world.users["member"]
    if case == "access":
        await deny(world, document, member)
    elif case in ("left", "role"):
        row = (
            await db_session.execute(
                select(OrganizationMember).where(OrganizationMember.user_id == member.id)
            )
        ).scalar_one()
        if case == "left":
            await db_session.delete(row)
        else:
            row.role = "billing_admin"
    elif case == "taken over":
        automation.owner_id = world.user_id("owner")
    else:
        db_session.add(AutomationOrgSettings(organization_id=world.organization_id, enabled=False))
    await db_session.commit()
    expected = {"access": "nothing_visible", "switch": "stopped"}.get(case, "owner_gone")
    assert await _deliver(world, result) == expected
    assert await _notices(world) == []
    assert await outbox_rows(db_session, EMAIL_TASK) == []


# --- e-mail -------------------------------------------------------------------------------


async def _mail_task(world: World) -> dict[str, Any]:
    rows = await outbox_rows(world.session, EMAIL_TASK)
    assert len(rows) == 1
    assert rows[0].available_at is not None
    return dict(rows[0].kwargs)


async def _send(world: World, task: dict[str, Any]) -> int:
    return await send_email(
        organization_id=world.organization_id,
        user_id=world.user_id("member"),
        window=task["window"],
        session_factory=same_session(world.session),
    )


async def test_one_email_for_a_quarter_of_an_hour(
    db_session: AsyncSession, broker: Broker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    world = await make_world(db_session)
    document = await add_document(world)
    names = [f"Digest {number}" for number in range(12)]
    for name in names:
        automation = await add_automation(world, name=name, email_enabled=True)
        await _deliver(world, await _result(world, automation, document), NOW + MINUTE)
    silent = await add_automation(world, name="No mail")
    await _deliver(world, await _result(world, silent, document), NOW + MINUTE)
    task = await _mail_task(world)
    assert await _send(world, task) == 12
    assert await _send(world, task) == 12  # the task ran twice: still one e-mail
    [mail] = await outbox_rows(db_session, SEND_TASK)
    values = mail.kwargs
    assert values["recipient_email"] == world.users["member"].email
    assert values["subject"] == "12 new results"
    context = values["template_context"]
    assert (len(context["names"]), context["more"]) == (10, 2)
    assert "secret title" not in str(values) and "No mail" not in str(values)
    assert broker.names().count(SEND_TASK) == 1
    html = render_email_template(
        values["template_name"], values["template_context"] | {"subject": values["subject"]}
    )
    assert "and 2 more" in str(html) and "Change or pause them" in str(html)


@pytest.mark.parametrize(
    "case", ["off", "admin", "preference", "no address", "later access", "later off"]
)
async def test_no_email_when_somebody_said_no(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(settings, "email_enabled", case != "off")
    world = await make_world(db_session)
    member = world.users["member"]
    document, automation = (
        await add_document(world),
        await add_automation(world, email_enabled=True),
    )
    if case == "admin":
        db_session.add(
            AutomationOrgSettings(organization_id=world.organization_id, email_allowed=False)
        )
    elif case == "preference":
        db_session.add(
            UserNotificationPreference(
                organization_id=world.organization_id,
                user_id=member.id,
                event_type=EmailEventType.automation_result.value,
                email_enabled=False,
            )
        )
    elif case == "no address":
        member.email = ""
    await db_session.commit()
    assert await _deliver(world, await _result(world, automation, document)) == "delivered"
    if not case.startswith("later"):
        assert await outbox_rows(db_session, EMAIL_TASK) == []
        return
    task = await _mail_task(world)
    if case == "later access":
        await deny(world, document, member)
    else:
        (await fresh(db_session, automation)).email_enabled = False
        await db_session.commit()
    assert await _send(world, task) == 0
    assert await outbox_rows(db_session, SEND_TASK) == []


async def test_a_single_result_is_named_and_others_are_not_reached(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    world = await make_world(db_session)
    automation = await add_automation(world, name="Dates", email_enabled=True)
    result = await _result(world, automation, await add_document(world))
    await _deliver(world, result)
    task = await _mail_task(world)
    stranger = await make_world(db_session, "member")
    assert await _send(stranger, task) == 0
    assert await _deliver(stranger, result) == "already_done"
    assert await _send(world, task) == 1
    [mail] = await outbox_rows(db_session, SEND_TASK)
    assert mail.kwargs["subject"] == "New result: Dates"
