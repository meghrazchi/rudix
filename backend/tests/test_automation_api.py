"""Preview, turn on, edit, pause, run, and delete over HTTP (AU-05, AU-09)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.interfaces.http.automation_access import _caller, now
from app.models.automation import Automation, AutomationOrgSettings, AutomationSeenDocument
from app.models.automation_result import AutomationResult
from app.models.usage import AuditLog
from tests.automation_api_support import Api, code_of
from tests.automation_support import (
    NOW,
    add_automation,
    add_document,
    add_result,
    add_run,
    add_user,
    fresh,
    make_world,
)

pytest_plugins = [
    "tests.automation_support",
    "tests.automation_api_support",
    "tests.cov_http3_support",
]
pytestmark = [pytest.mark.both_dialects, pytest.mark.asyncio]
WEEK = timedelta(days=7)


async def _count(api: Api, model: Any) -> int:
    query = select(func.count()).select_from(model)
    return int((await api.world.session.execute(query)).scalar_one())


async def test_the_gallery_shows_what_a_person_can_use(api: Api) -> None:
    for who, count in (("member", 4), ("viewer", 4), ("admin", 5)):
        body = (await api.call("GET", "/gallery", who=who)).json()
        assert (len(body["items"]), body["switch"]) == (count, "on")
    items = {item["recipe_key"]: item for item in body["items"]}
    assert items["repeat_question"]["required"] == ["question"]
    assert items["repeat_question"]["default_settings"]["scope"]["mode"] == "all"
    assert (items["dates_ahead"]["cost"], items["weekly_changes"]["cost"]) == ("none", "low")


async def test_a_preview_becomes_the_automation_and_its_first_result(api: Api) -> None:
    document = await add_document(
        api.world, "contract.pdf", expiry_date=(NOW + timedelta(days=20)).date()
    )
    started = await api.call("POST", "/preview", json={"recipe_key": "dates_ahead"})
    assert started.status_code == 202
    run = started.json()
    assert (run["kind"], run["status"], run["result_id"]) == ("preview", "queued", None)
    # Nobody else can follow it, and it is not listed.
    assert code_of(await api.call("GET", f"/runs/{run['id']}", who="owner"))[0] == 404
    assert (await api.call("GET", "")).json()["items"] == []
    assert await api.execute(run["id"]) == "news"

    done = (await api.call("GET", f"/runs/{run['id']}")).json()
    assert (done["status"], done["outcome"]) == ("finished", "news")
    shown = (await api.call("GET", f"/results/{done['result_id']}")).json()
    assert shown["parts"][0]["content"]["document_id"] == str(document.id)
    assert shown["can"] == {"rate": False, "follow_up": False, "edit": False}
    assert (await api.call("GET", "/results")).json()["items"] == []

    created = await api.create(preview_run_id=run["id"], options={"email": True})
    assert created.status_code == 201
    body = created.json()
    assert body["id"] == run["automation_id"]
    assert (body["status"], body["options"]["email"]) == ("active", True)
    assert body["next_run_at"].startswith("2027-01-04T07:00")
    assert body["limits"] == {"active": 1, "maximum": settings.automation_max_active_per_user}
    inbox = (await api.call("GET", "/results")).json()
    assert [(i["id"], i["kind"]) for i in inbox["items"]] == [(done["result_id"], "news")]
    # Its memory is that of the preview: nothing is told twice.
    assert (await api.call("POST", f"/{body['id']}/run")).status_code == 202
    [again] = [r for r in await api.run_of(body["id"]) if r.kind == "manual"]
    assert await api.execute(str(again.id)) == "nothing_new"


@pytest.mark.parametrize("change", ["settings", "not finished", "unknown", "other person"])
async def test_another_preview_is_not_taken(api: Api, change: str) -> None:
    who = "owner" if change == "other person" else "member"
    run = (await api.call("POST", "/preview", who=who, json={"recipe_key": "dates_ahead"})).json()
    if change != "not finished":
        await api.execute(run["id"])
    created = await api.create(
        preview_run_id=str(uuid4()) if change == "unknown" else run["id"],
        settings={"days": 7} if change == "settings" else {},
    )
    assert created.status_code == 201
    assert created.json()["id"] != run["automation_id"]
    assert (await api.call("GET", "/results")).json()["items"] == []


async def test_a_preview_with_nothing_to_show_is_kept_as_nothing_new(api: Api) -> None:
    run = (await api.call("POST", "/preview", json={"recipe_key": "dates_ahead"})).json()
    await api.execute(run["id"])
    assert (await api.create(preview_run_id=run["id"])).status_code == 201
    [item] = (await api.call("GET", "/results")).json()["items"]
    assert item["kind"] == "nothing_new"


async def test_the_same_request_twice_makes_one(api: Api) -> None:
    first, second = await api.create(key="same-key"), await api.create(key="same-key")
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]
    other = await api.create(key="same-key", name="Another")
    assert code_of(other) == (409, "idempotency_conflict")
    assert (await api.create(key="same-key", who="owner")).status_code == 201
    assert await _count(api, Automation) == 2


@pytest.mark.parametrize(
    ("body", "code", "field"),
    [
        ({"recipe_key": "nothing"}, "settings_invalid", "recipe_key"),
        ({"recipe_key": "source_problems"}, "recipe_not_allowed", None),
        ({"settings": {"days": 0}}, "settings_invalid", "settings.days"),
        ({"settings": {"scope": {"mode": "collections"}}}, "scope_empty", "settings.scope"),
        ({"settings": {"tool": "x"}}, "settings_invalid", "settings.tool"),
        ({"schedule": {"kind": "on_change"}, "recipe_key": "dates_ahead"}, "settings_invalid", "schedule.kind"),
        ({"options": {"ends_at": NOW.isoformat()}}, "settings_invalid", "options.ends_at"),
    ],
)  # fmt: skip
async def test_wrong_settings_name_the_field(
    api: Api, body: dict[str, Any], code: str, field: str | None
) -> None:
    refused = await api.create(**body)
    assert refused.json()["error"]["code"] == code, refused.text
    assert field is None or field in refused.text


async def test_names_and_time_zones_are_checked(api: Api) -> None:
    for body in (
        {"name": "   "},
        {"name": "x" * 121},
        {"schedule": {"kind": "daily", "timezone": "Mars/One"}},
        {"organization_id": str(uuid4())},
    ):
        assert (await api.create(**body)).status_code == 422
    assert (await api.create(key="short")).status_code == 422


async def test_short_intervals_are_refused(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "automation_min_interval_minutes", 1440)
    changes = {"recipe_key": "topic_watch", "settings": {"topic": "Acme"}}
    hourly = {"kind": "on_change", "at_most": "hourly"}
    assert code_of(await api.create(**changes, schedule=hourly)) == (422, "interval_too_short")
    daily = {"kind": "on_change", "at_most": "daily"}
    assert (await api.create(**changes, schedule=daily)).status_code == 201
    manual = await api.create(schedule={"kind": "manual"})
    assert manual.json()["next_run_at"] is None


async def test_the_number_is_limited_per_person_and_organization(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_max_active_per_user", 1)
    first = (await api.create()).json()
    refused = await api.create()
    assert code_of(refused) == (409, "automation_limit_reached")
    await api.call("POST", f"/{first['id']}/pause")
    assert (await api.create()).status_code == 201
    assert code_of(await api.call("POST", f"/{first['id']}/resume"))[1] == (
        "automation_limit_reached"
    )
    monkeypatch.setattr(settings, "automation_max_active_per_org", 1)
    assert "organization" in (await api.create(who="owner")).text


async def test_an_edit_needs_the_current_revision_and_clears_the_memory(api: Api) -> None:
    document = await add_document(api.world)
    created = (await api.create()).json()
    path, row_id = f"/{created['id']}", UUID(created["id"])
    row = await api.world.session.get(Automation, row_id)
    assert row is not None
    row.last_fingerprint, row.last_success_at = "f", NOW
    api.world.session.add(
        AutomationSeenDocument(
            organization_id=api.world.organization_id,
            automation_id=row_id,
            document_id=document.id,
            marker="m",
        )
    )
    await api.world.session.commit()

    async def patch(**body: Any) -> Any:
        return await api.call("PATCH", path, json=body)

    ends = (NOW + WEEK).isoformat()
    body = (await patch(revision=1, name=" New  name ", options={"ends_at": ends})).json()
    assert (body["revision"], body["name"]) == (2, "New name")
    # The same end again is fine also when it has passed.
    api.clock["now"] = NOW + 2 * WEEK
    assert (await patch(revision=2, options={"ends_at": ends})).json()["revision"] == 3
    assert (await fresh(api.world.session, row)).last_fingerprint == "f"
    conflict = await patch(revision=2, name="Old tab")
    assert code_of(conflict) == (409, "revision_conflict")

    schedule = {"kind": "daily", "time": "07:00"}
    body = (await patch(revision=3, settings={"days": 7}, schedule=schedule)).json()
    assert body["settings"]["days"] == 7
    assert body["next_run_at"].startswith("2027-01-12T07:00")
    row = await fresh(api.world.session, row)
    assert (row.last_fingerprint, row.last_success_at) == (None, None)
    assert await _count(api, AutomationSeenDocument) == 0
    # Nothing changed: no new revision.
    assert (await patch(revision=4, name="New name", settings={"days": 7})).json()["revision"] == 4
    actions = select(AuditLog.metadata_json).where(AuditLog.action == "automation.updated")
    logged = (await api.world.session.execute(actions)).scalars().all()
    assert "New name" not in str(logged)


async def test_pause_turn_on_and_delete(api: Api) -> None:
    created = (await api.create(options={"ends_at": (NOW + WEEK).isoformat()})).json()
    path = f"/{created['id']}"
    assert (await api.call("POST", f"{path}/resume")).json()["status"] == "active"
    paused = (await api.call("POST", f"{path}/pause")).json()
    assert (paused["status"], paused["pause_reason"], paused["next_run_at"]) == (
        "paused",
        "paused_by_user",
        None,
    )
    assert code_of(await api.call("POST", f"{path}/run")) == (409, "automation_paused")
    later = {"revision": 1, "schedule": {"kind": "daily"}}
    assert (await api.call("PATCH", path, json=later)).json()["next_run_at"] is None
    row = await api.world.session.get(Automation, UUID(created["id"]), populate_existing=True)
    assert row is not None
    row.pause_reason, row.failure_count = "ended", 2
    await api.world.session.commit()
    resumed = (await api.call("POST", f"{path}/resume")).json()
    assert (resumed["status"], resumed["options"]["ends_at"]) == ("active", None)

    document = await add_document(api.world)
    await add_result(api.world, row, parts=[({"text": "x"}, [document])])
    assert (await api.call("DELETE", path)).status_code == 204
    assert code_of(await api.call("GET", path)) == (404, "automation_not_found")
    assert (await api.call("GET", "/results")).json()["items"] == []
    if api.world.session.get_bind().dialect.name == "postgresql":  # SQLite cascades nothing
        assert await _count(api, AutomationResult) == 0


async def test_only_the_owner_reaches_an_automation(api: Api) -> None:
    created = (await api.create()).json()
    draft = (await api.call("POST", "/preview", json={"recipe_key": "dates_ahead"})).json()
    stranger = await make_world(api.world.session, "owner")
    foreign = await add_automation(stranger, owner="owner")
    for who, automation_id in (
        ("owner", created["id"]),
        ("member", str(foreign.id)),
        ("member", draft["automation_id"]),
        ("member", str(uuid4())),
        ("member", "not-an-id"),
    ):
        for method, path, body in (
            ("GET", "", None),
            ("PATCH", "", {"revision": 1, "name": "Mine"}),
            ("DELETE", "", None),
            ("POST", "/run", None),
            ("POST", "/pause", None),
            ("POST", "/resume", None),
        ):
            answer = await api.call(method, f"/{automation_id}{path}", who=who, json=body)
            assert code_of(answer) == (404, "automation_not_found"), (who, method, path)


async def test_run_now_is_limited(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    created = (await api.create()).json()
    path = f"/{created['id']}/run"
    run = (await api.call("POST", path)).json()
    busy = await api.call("POST", path)
    assert code_of(busy) == (409, "run_active")
    assert run["id"] in busy.text
    await api.execute(run["id"])
    monkeypatch.setattr(settings, "automation_manual_runs_per_hour", 1)
    assert code_of(await api.call("POST", path)) == (429, "rate_limited")
    # Per person, not per organization.
    other = (await api.create(who="owner")).json()
    assert (await api.call("POST", f"/{other['id']}/run", who="owner")).status_code == 202


async def test_a_used_up_budget_stops_only_what_costs_money(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "automation_org_monthly_budget_usd", 0)
    question = {"recipe_key": "repeat_question", "settings": {"question": "Who approves travel?"}}
    assert code_of(await api.call("POST", "/preview", json=question)) == (429, "budget_reached")
    assert await _count(api, Automation) == 0
    free = await api.call("POST", "/preview", json={"recipe_key": "dates_ahead"})
    assert free.status_code == 202


async def test_switches_stop_new_work_and_keep_the_rest(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = (await api.create()).json()
    path = f"/{created['id']}"
    api.world.session.add(
        AutomationOrgSettings(organization_id=api.world.organization_id, enabled=False)
        if await _count(api, AutomationOrgSettings) == 0
        else await _org_off(api)
    )
    await api.world.session.commit()
    for call in (
        api.create(),
        api.call("POST", f"{path}/run"),
        api.call("POST", "/preview", json={"recipe_key": "dates_ahead"}),
        api.call("POST", "/draft", json={"text": "Every Monday: news"}),
    ):
        assert code_of(await call) == (403, "automations_disabled")
    listed = (await api.call("GET", "")).json()
    assert (listed["switch"], len(listed["items"])) == ("disabled_by_admin", 1)
    assert (await api.call("POST", f"{path}/pause")).status_code == 200
    assert code_of(await api.call("POST", f"{path}/resume"))[1] == "automations_disabled"
    monkeypatch.setattr(settings, "automations_paused", True)
    assert (await api.call("GET", "/gallery")).json()["switch"] == "paused_by_operator"
    monkeypatch.setattr(settings, "feature_enable_automations", False)
    assert (await api.call("GET", "")).status_code == 403


async def _org_off(api: Api) -> AutomationOrgSettings:
    row = (await api.world.session.execute(select(AutomationOrgSettings))).scalar_one()
    row.enabled = False
    return row


async def test_automations_that_are_never_opened_are_marked(api: Api) -> None:
    document = await add_document(api.world)
    ignored, opened = await add_automation(api.world), await add_automation(api.world)
    results = [
        await add_result(api.world, row, parts=[({"text": "x"}, [document])])
        for row in (ignored, opened)
        for _ in range(8)
    ]
    assert (await api.call("PUT", f"/results/{results[-1].id}/read")).status_code == 204
    items = {i["id"]: i["unused"] for i in (await api.call("GET", "")).json()["items"]}
    assert items == {str(ignored.id): True, str(opened.id): False}


async def test_a_run_shows_when_it_is_tried_again(api: Api) -> None:
    row = await add_automation(api.world)
    run = await add_run(api.world, row, retry_at=NOW + timedelta(minutes=5))
    body = (await api.call("GET", f"/runs/{run.id}")).json()
    assert body["retry_at"] is not None
    assert code_of(await api.call("GET", "/runs/x")) == (404, "run_not_found")


async def test_keys_and_other_roles_cannot_use_automations(api: Api) -> None:
    await add_user(api.world, "billing_admin")
    assert (await api.call("GET", "", who="billing_admin")).status_code == 403

    class Request:
        class state:
            request_id = None

    def principal(**values: Any) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            **{
                "user_id": str(uuid4()),
                "organization_id": str(uuid4()),
                "roles": ["member"],
                "auth_provider": "test",
            }
            | values
        )

    with pytest.raises(HTTPException) as refused:
        _caller(Request(), principal(api_key_permissions=frozenset()))  # type: ignore[arg-type]
    assert refused.value.status_code == 403
    with pytest.raises(HTTPException):
        _caller(Request(), principal(organization_id=None))  # type: ignore[arg-type]
    assert now().tzinfo is not None
