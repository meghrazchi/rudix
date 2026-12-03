"""The agent tool cache key follows the access the tools check (R13-06): real permission
fingerprint over ``list``/``view`` and every non-deleted status, no stubs."""

from __future__ import annotations

import pytest
from chat_b2_support import make_world, principal_for
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_tool_cache_r13_06 import _FakeCache, _spec, _Tool

from app.application.chat.permission_fingerprint import (
    CHAT_ACTIONS,
    LISTING_ACTIONS,
    NOT_DELETED,
    compute_permission_fingerprint,
)
from app.core.config import settings
from app.domains.agents.schemas import ToolCall
from app.domains.agents.services import AgentToolExecutor, ToolRegistry
from app.domains.agents.services import tool_result_cache as trc
from app.models import User
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember

pytestmark = pytest.mark.asyncio


async def test_a_deny_on_a_processing_document_is_a_cache_miss(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeCache()
    monkeypatch.setattr(trc, "read_many", fake.read_many)
    monkeypatch.setattr(trc, "write_many", fake.write_many)
    monkeypatch.setattr(trc, "cache_available", lambda: True)
    monkeypatch.setattr(settings, "agent_tool_cache_enabled", True)
    world = await make_world(db_session, monkeypatch)
    (document_id, _chunk) = next(iter(world.seeded.values()))
    # Not indexed: the chat/cite fingerprint never covered this document.
    await db_session.execute(
        update(Document).where(Document.id == document_id).values(status="processing")
    )
    member = User(
        organization_id=world.organization.id,
        external_auth_id="tc-member",
        email="tc-member@example.com",
    )
    db_session.add(member)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=world.organization.id,
            user_id=member.id,
            role=OrganizationRole.member.value,
        )
    )
    await db_session.commit()
    principal = principal_for(member, world.organization, OrganizationRole.member)
    tool = _Tool()
    registry = ToolRegistry()
    registry.register_tool(spec=_spec(required_roles=["member", "admin"]), handler=tool)
    executor = AgentToolExecutor(registry=registry)

    async def call() -> None:
        result = await executor.execute(
            session=db_session,
            call=ToolCall(
                run_id="run-1",
                tool_name="search_documents",
                organization_id=str(world.organization.id),
                user_id=str(member.id),
                arguments={"query": "x"},
            ),
            principal=principal,
            request_id="req",
        )
        assert result.success

    await call()
    await call()
    assert len(tool.calls) == 1  # unchanged access: the second call hit

    db_session.add(
        ResourceAccessDeny(
            organization_id=world.organization.id,
            user_id=member.id,
            principal_type="user",
            principal_value=str(member.id),
            resource_type="document",
            resource_id=str(document_id),
            action="read_only",
            status="active",
        )
    )
    await db_session.commit()
    await call()

    assert len(tool.calls) == 2  # the deny changed the key


async def test_the_listing_fingerprint_differs_from_the_chat_fingerprint(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    (document_id, _chunk) = next(iter(world.seeded.values()))
    await db_session.execute(
        update(Document).where(Document.id == document_id).values(status="processing")
    )
    common = {
        "principal": world.principal,
        "organization_id": world.organization.id,
        "user_id": world.user.id,
        "user_roles": ["member"],
        "document_ids": None,
        "max_documents": 10,
    }
    chat = await compute_permission_fingerprint(db_session, actions=CHAT_ACTIONS, **common)  # type: ignore[arg-type]
    listing = await compute_permission_fingerprint(
        db_session,
        actions=LISTING_ACTIONS,
        statuses=NOT_DELETED,
        **common,  # type: ignore[arg-type]
    )
    assert chat is not None and listing is not None and chat != listing
