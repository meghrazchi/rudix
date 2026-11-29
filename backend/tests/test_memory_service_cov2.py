"""Coverage round 2: org workflow memory service helpers and edge paths."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.memory.schemas.memory import (
    CreateWorkflowRequest,
    UpdateWorkflowRequest,
    WorkflowStepIn,
)
from app.domains.memory.services import memory_service as svc
from app.models.organization import Organization
from app.models.user import User

pytestmark = pytest.mark.asyncio


def test_json_helpers_tolerate_empty_and_malformed_input() -> None:
    assert svc._steps_to_json(None) is None
    assert svc._steps_to_json([]) is None
    assert svc._steps_from_json(None) == []
    assert svc._steps_from_json("{not json") == []
    assert svc._steps_from_json('[{"unexpected": 1}]') == []
    assert svc._steps_from_json("[1, 2]") == []
    step = WorkflowStepIn(label="Collect")
    restored = svc._steps_from_json(svc._steps_to_json([step]))
    assert [s.label for s in restored] == ["Collect"]

    assert svc._role_scope_to_csv(None) is None
    assert svc._role_scope_to_csv([]) is None
    assert svc._role_scope_to_csv(["admin", "member"]) == "admin,member"
    assert svc._role_scope_from_csv(None) is None
    assert svc._role_scope_from_csv("admin, ,member") == ["admin", "member"]

    assert svc._collection_ids_to_json(None) is None
    assert svc._collection_ids_to_json([]) == "[]"
    assert svc._collection_ids_from_json(None) is None
    assert svc._collection_ids_from_json("not json") is None
    assert svc._collection_ids_from_json('{"a": 1}') is None
    assert svc._collection_ids_from_json('["c1"]') == ["c1"]

    assert svc._extra_defaults_to_json(None) is None
    assert svc._extra_defaults_to_json({"k": 1}) == '{"k": 1}'
    assert svc._extra_defaults_from_json(None) is None
    assert svc._extra_defaults_from_json("oops") is None
    assert svc._extra_defaults_from_json("[1]") is None
    assert svc._extra_defaults_from_json('{"k": 1}') == {"k": 1}


def test_role_visibility_without_scope_is_open_to_everyone() -> None:
    open_wf = SimpleNamespace(role_scope=None)
    scoped = SimpleNamespace(role_scope="admin,owner")
    assert svc._is_role_visible(open_wf, "viewer") is True  # type: ignore[arg-type]
    assert svc._is_role_visible(scoped, "viewer") is False  # type: ignore[arg-type]
    assert svc._is_role_visible(scoped, "admin") is True  # type: ignore[arg-type]


async def _seed(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="Mem Org", slug=f"mem-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"mem-{uuid4().hex[:8]}",
        email=f"{uuid4().hex[:8]}@example.com",
        display_name="Mem User",
    )
    db.add(user)
    await db.commit()
    return org, user


async def test_workflow_lifecycle_visibility_and_guards(db_session: AsyncSession) -> None:
    service = svc.OrgWorkflowService()
    org, user = await _seed(db_session)
    other_org, other_user = await _seed(db_session)
    card_id = uuid4()

    created = await service.create(
        db_session,
        organization_id=org.id,
        created_by_id=user.id,
        payload=CreateWorkflowRequest(
            name="Admin only", role_scope=["admin"], verified_knowledge_card_id=str(card_id)
        ),
    )
    assert created.verified_knowledge_card_id == str(card_id)
    wf_id = UUID(created.workflow_id)

    # role scope hides the workflow from viewers; other orgs never see it
    assert (
        await service.get(db_session, workflow_id=wf_id, organization_id=org.id, user_role="viewer")
        is None
    )
    assert (
        await service.get(db_session, workflow_id=wf_id, organization_id=org.id, user_role="admin")
        is not None
    )
    assert (
        await service.get(
            db_session, workflow_id=wf_id, organization_id=other_org.id, user_role="admin"
        )
        is None
    )

    # unknown workflow
    missing = uuid4()
    assert (
        await service.update(
            db_session,
            workflow_id=missing,
            organization_id=org.id,
            requestor_id=user.id,
            requestor_role="admin",
            payload=UpdateWorkflowRequest(name="x"),
            is_admin=True,
        )
        is None
    )
    assert not await service.increment_use(db_session, workflow_id=missing, organization_id=org.id)
    assert not await service.admin_archive(db_session, workflow_id=missing, organization_id=org.id)
    assert not await service.admin_delete(db_session, workflow_id=missing, organization_id=org.id)

    # non-creator, non-admin may not edit
    with pytest.raises(PermissionError, match="creator or an admin"):
        await service.update(
            db_session,
            workflow_id=wf_id,
            organization_id=org.id,
            requestor_id=other_user.id,
            requestor_role="member",
            payload=UpdateWorkflowRequest(name="Hijack"),
            is_admin=False,
        )

    # replace, then clear, the verified knowledge card
    new_card = uuid4()
    replaced = await service.update(
        db_session,
        workflow_id=wf_id,
        organization_id=org.id,
        requestor_id=user.id,
        requestor_role="member",
        payload=UpdateWorkflowRequest(verified_knowledge_card_id=str(new_card)),
        is_admin=False,
    )
    assert replaced is not None and replaced.verified_knowledge_card_id == str(new_card)
    cleared = await service.update(
        db_session,
        workflow_id=wf_id,
        organization_id=org.id,
        requestor_id=user.id,
        requestor_role="member",
        payload=UpdateWorkflowRequest(verified_knowledge_card_id=""),
        is_admin=False,
    )
    assert cleared is not None and cleared.verified_knowledge_card_id is None

    # archived workflows cannot be edited or counted as used
    assert await service.admin_archive(db_session, workflow_id=wf_id, organization_id=org.id)
    with pytest.raises(ValueError, match="archived"):
        await service.update(
            db_session,
            workflow_id=wf_id,
            organization_id=org.id,
            requestor_id=user.id,
            requestor_role="admin",
            payload=UpdateWorkflowRequest(name="Late"),
            is_admin=True,
        )
    assert not await service.increment_use(db_session, workflow_id=wf_id, organization_id=org.id)
    assert await service.admin_delete(db_session, workflow_id=wf_id, organization_id=org.id)


async def test_list_active_hides_role_scoped_workflows(db_session: AsyncSession) -> None:
    service = svc.OrgWorkflowService()
    org, user = await _seed(db_session)
    for name, scope in (("Open", None), ("Admins", ["admin"])):
        await service.create(
            db_session,
            organization_id=org.id,
            created_by_id=user.id,
            payload=CreateWorkflowRequest(name=name, role_scope=scope),
        )
    viewer = await service.list_active(db_session, organization_id=org.id, user_role="viewer")
    admin = await service.list_active(db_session, organization_id=org.id, user_role="admin")
    assert [w.name for w in viewer.items] == ["Open"] and viewer.total == 1
    assert sorted(w.name for w in admin.items) == ["Admins", "Open"]
