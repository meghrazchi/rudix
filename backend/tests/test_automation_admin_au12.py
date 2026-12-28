"""Admin page, budget, switch, and automations of people who leave (AU-08, AU-12)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.application.automations.owner_changes import pause_all_of
from app.core.config import settings
from app.domains.scim.services.scim_service import SCIMService
from app.models.automation import Automation, AutomationOrgSettings, AutomationSeenDocument
from app.models.enums import OrganizationRole
from app.models.notification import Notification
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from tests.automation_api_support import ADMIN, Api, code_of
from tests.automation_support import (
    NOW,
    add_automation,
    add_document,
    add_result,
    add_run,
    fresh,
    make_world,
)

pytest_plugins = [
    "tests.automation_support",
    "tests.automation_api_support",
    "tests.cov_http3_support",
]
pytestmark = [pytest.mark.both_dialects, pytest.mark.asyncio]


async def _list(api: Api, **params: Any) -> dict[str, Any]:
    answer = await api.call("GET", ADMIN, who="admin", params=params)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


async def test_admins_see_names_and_cost_but_no_content(api: Api) -> None:
    world = api.world
    document = await add_document(world)
    private = {"question": "Is my contract ending?"}
    mine = await add_automation(
        world, name="A", recipe_key="repeat_question", settings=private, created_at=NOW
    )
    broken = await add_automation(
        world, name="B", failure_count=1, created_at=NOW - timedelta(hours=1)
    )
    gone = await add_automation(
        world,
        name="C",
        status="paused",
        pause_reason="owner_left",
        next_run_at=None,
        created_at=NOW - timedelta(hours=1),
    )
    # A fixed date for every row: SQLite writes its own default without fractions of a second,
    # and then finds the last row of a page again on the next one.
    await add_automation(
        world,
        name="D",
        status="paused",
        pause_reason="paused_by_user",
        next_run_at=None,
        created_at=NOW - timedelta(hours=2),
    )
    await add_automation(world, name="Preview", status="draft", next_run_at=None)
    stranger = await make_world(world.session, "owner")
    foreign = await add_automation(stranger, owner="owner", name="Foreign")
    await add_result(world, mine, parts=[({"text": "secret"}, [document])])
    for days, cost in ((0, 0.2), (0, 0.1), (40, 5.0)):
        await add_run(
            world,
            mine,
            status="finished",
            cost_usd=cost,
            created_at=NOW - timedelta(days=days),
        )

    everything: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = await _list(api, limit=1, **({"cursor": cursor} if cursor else {}))
        everything += page["items"]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    names = [item["name"] for item in everything]
    assert sorted(names) == ["A", "B", "C", "D"]
    first = next(item for item in everything if item["name"] == "A")
    assert first["cost_this_month_usd"] == 0.3
    assert first["owner_name"] == world.users["member"].email
    assert "contract ending" not in str(everything) and "secret" not in str(everything)
    assert "settings" not in first
    attention = await _list(api, needs_attention=True)
    assert {item["name"] for item in attention["items"]} == {"B", "C"}

    # Members do not see the page; other organizations are not found.
    for method, path in (
        ("GET", ADMIN),
        ("GET", f"{ADMIN}/settings"),
        ("POST", f"{ADMIN}/{mine.id}/pause"),
        ("POST", f"{ADMIN}/{gone.id}/take-over"),
    ):
        assert (await api.call(method, path)).status_code == 403
    draft = await add_automation(world, status="draft", next_run_at=None)
    for automation_id in (foreign.id, uuid4(), "x", draft.id):
        for action in ("pause", "take-over"):
            answer = await api.call("POST", f"{ADMIN}/{automation_id}/{action}", who="admin")
            assert code_of(answer) == (404, "automation_not_found")
    assert broken.id != gone.id


async def test_a_pause_by_an_admin_is_told_and_stays(api: Api) -> None:
    row = await add_automation(api.world)
    own = await add_automation(api.world, owner="admin")
    for automation in (row, own):
        path = f"{ADMIN}/{automation.id}/pause"
        assert (await api.call("POST", path, who="admin")).status_code == 204
    notice = select(Notification.message).where(Notification.user_id == api.world.user_id("member"))
    assert (await api.world.session.execute(notice)).scalar_one() == "An admin paused it."
    assert code_of(await api.call("POST", f"/{row.id}/resume")) == (403, "paused_by_admin")
    assert (await api.call("POST", f"/{own.id}/resume", who="admin")).status_code == 200


async def test_budget_switch_and_email_setting(api: Api) -> None:
    async def put(**body: Any) -> dict[str, Any]:
        answer = await api.call("PUT", f"{ADMIN}/settings", who="admin", json=body)
        assert answer.status_code == 200, answer.text
        return dict(answer.json())

    read = (await api.call("GET", f"{ADMIN}/settings", who="admin")).json()
    assert read == {
        "enabled": True,
        "email_allowed": True,
        "monthly_budget_usd": settings.automation_org_monthly_budget_usd,
        "budget_is_default": True,
        "used_this_month_usd": 0.0,
        "results_this_month": 0,
        "switch": "on",
    }
    changed = await put(enabled=False, email_allowed=False, monthly_budget_usd=5)
    assert (changed["switch"], changed["enabled"], changed["email_allowed"]) == (
        "disabled_by_admin",
        False,
        False,
    )
    assert (changed["monthly_budget_usd"], changed["budget_is_default"]) == (5, False)
    row = (await api.world.session.execute(select(AutomationOrgSettings))).scalar_one()
    row.budget_warned, row.budget_month, row.budget_used_usd = "2026-12:80", "2026-12", 4.5
    await api.world.session.commit()
    result_of = await add_automation(api.world)
    await add_result(api.world, result_of, created_at=NOW)
    await add_result(api.world, result_of, kind="preview", created_at=NOW)
    same = await put(enabled=True)
    assert (same["used_this_month_usd"], same["results_this_month"]) == (4.5, 1)
    assert (await fresh(api.world.session, row)).budget_warned == "2026-12:80"
    assert (await put(use_default_budget=True))["budget_is_default"]
    assert (await fresh(api.world.session, row)).budget_warned is None
    await put()  # nothing changed, nothing recorded
    logged = select(AuditLog).where(AuditLog.action == "automation.settings.updated")
    assert len((await api.world.session.execute(logged)).scalars().all()) == 3
    refused = await api.call(
        "PUT", f"{ADMIN}/settings", who="admin", json={"monthly_budget_usd": -1}
    )
    assert refused.status_code == 422


# --- people who leave ---------------------------------------------------------------------


async def test_a_taken_over_automation_starts_empty_and_shows_nothing_old(api: Api) -> None:
    session = api.world.session
    document = await add_document(api.world)
    row = await add_automation(
        api.world,
        email_enabled=True,
        last_fingerprint="f",
        last_success_at=NOW,
        last_news_at=NOW,
        idempotency_key="k" * 8,
        request_hash="h",
    )
    old = await add_result(api.world, row, parts=[({"text": "private"}, [document])])
    session.add(
        AutomationSeenDocument(
            organization_id=api.world.organization_id,
            automation_id=row.id,
            document_id=document.id,
            marker="m",
        )
    )
    await session.commit()
    path = f"{ADMIN}/{row.id}/take-over"
    assert code_of(await api.call("POST", path, who="admin")) == (409, "owner_active")
    paused = await pause_all_of(
        session,
        organization_id=api.world.organization_id,
        user_id=api.world.user_id("member"),
        now=NOW,
    )
    await session.commit()
    assert paused == 1
    taken = await api.call("POST", path, who="admin")
    assert taken.status_code == 200
    assert (taken.json()["status"], taken.json()["pause_reason"]) == ("paused", "taken_over")
    assert taken.json()["options"]["email"] is False
    row = await fresh(session, row)
    assert (row.owner_id, row.last_fingerprint, row.last_success_at) == (
        api.world.user_id("admin"),
        None,
        None,
    )
    assert (await session.execute(select(AutomationSeenDocument))).first() is None
    assert code_of(await api.call("POST", path, who="admin")) == (409, "already_yours")
    # The results of the person before belong to nobody.
    for who in ("admin", "member"):
        assert (await api.call("GET", f"/results/{old.id}", who=who)).status_code == 404
        assert (await api.call("GET", "/results", who=who)).json()["items"] == []
    assert (await api.call("POST", f"/{row.id}/resume", who="admin")).status_code == 200


async def test_an_automation_of_a_deleted_person_can_be_taken_over(api: Api) -> None:
    row = await add_automation(
        api.world, status="paused", pause_reason="owner_left", next_run_at=None
    )
    row.owner_id = None
    await api.world.session.commit()
    items = (await _list(api))["items"]
    assert (items[0]["owner_id"], items[0]["owner_name"]) == (None, None)
    assert (await api.call("POST", f"{ADMIN}/{row.id}/take-over", who="admin")).status_code == 200


async def _member_id(api: Api, who: str) -> UUID:
    query = select(OrganizationMember.id).where(
        OrganizationMember.user_id == api.world.user_id(who)
    )
    return (await api.world.session.execute(query)).scalar_one()


@pytest.mark.parametrize("how", ["deactivate", "remove"])
async def test_the_team_page_stops_automations_of_the_person(api: Api, how: str) -> None:
    row, other = await add_automation(api.world), await add_automation(api.world, owner="viewer")
    path = f"/api/v1/team/members/{await _member_id(api, 'member')}"
    if how == "deactivate":
        answer = await api.call("POST", f"{path}/deactivate", who="owner")
    else:
        answer = await api.call("DELETE", path, who="owner")
    assert answer.status_code in (200, 204), answer.text
    row, other = await fresh(api.world.session, row), await fresh(api.world.session, other)
    assert (row.status, row.pause_reason, row.next_run_at) == ("paused", "owner_left", None)
    assert other.status == "active"


@pytest.mark.parametrize("how", ["deactivate", "delete"])
async def test_directory_sync_stops_automations_of_the_person(api: Api, how: str) -> None:
    session = api.world.session
    row = await add_automation(api.world)
    config = OrgSCIMConfig(
        organization_id=api.world.organization_id, enabled=True, token_hash="h", token_hint="abcd"
    )
    session.add(config)
    await session.commit()
    user = await session.get(User, api.world.user_id("member"))
    assert user is not None
    service = SCIMService()
    if how == "delete":
        await service.deprovision_user(session, user=user, config=config)
    else:
        await service.set_active(session, user=user, is_active=False, config=config)
    await session.commit()
    row = await session.get(Automation, row.id, populate_existing=True)
    assert (row.status, row.pause_reason) == ("paused", "owner_left")
    assert OrganizationRole.member.value == "member"
