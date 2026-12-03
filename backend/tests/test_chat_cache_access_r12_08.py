"""Hit-time access re-check of the retrieval and answer caches (1.2.0, R12-08).

The permission fingerprint is computed once per run, before retrieval, so an access change
during a run (a grant or revoke changes no document marker) can leave a cached result under
a fingerprint shared with a principal who may not cite it. Every hit is re-checked against
the principal's current cite access.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from chat_b2_support import B2World, install_fake_redis, make_world, principal_for, run_pipeline
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline import cache_access
from app.core.config import settings
from app.models.authorization import ResourceAccessDeny
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

pytestmark = [pytest.mark.asyncio]

_KEYS = "app.application.chat.pipeline.cache_keys.compute_permission_fingerprint"


async def _same_fingerprint(*_args: Any, **_kwargs: Any) -> str:
    # The race: both principals resolve the fingerprint the first run stored under.
    return "shared-fingerprint"


async def _member(db_session: AsyncSession, world: B2World) -> User:
    user = User(
        organization_id=world.organization.id,
        external_auth_id=f"b2-race-{uuid4().hex[:8]}",
        email=f"b2-race-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=world.organization.id,
            user_id=user.id,
            role=OrganizationRole.member.value,
        )
    )
    await db_session.commit()
    return user


async def _deny_cite(db_session: AsyncSession, world: B2World, user: User) -> str:
    (document_id, _chunk_id) = next(iter(world.seeded.values()))
    db_session.add(
        ResourceAccessDeny(
            organization_id=world.organization.id,
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            resource_type="document",
            resource_id=str(document_id),
            action="cite",
            status="active",
        )
    )
    await db_session.commit()
    return str(document_id)


@pytest.mark.isolation
async def test_stale_fingerprint_never_serves_an_uncitable_document(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    restricted = await _member(db_session, world)
    document_id = await _deny_cite(db_session, world, restricted)
    monkeypatch.setattr(_KEYS, _same_fingerprint)
    counted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        cache_access, "record_chat_result_cache", lambda c, r: counted.append((c, r))
    )

    first = await run_pipeline(db_session, world.principal)
    assert any(str(c.document_id) == document_id for c in first.generation.citations)

    ctx = await run_pipeline(
        db_session, principal_for(restricted, world.organization, OrganizationRole.member)
    )

    assert ctx.cache.fingerprint == "shared-fingerprint"
    assert "permission_fingerprint" in ctx.latencies_ms
    assert ctx.cache.answer_hit is None and ctx.cache.retrieval_hit is False
    assert world.calls("answer") >= 1
    assert all(str(c.document_id) != document_id for c in ctx.generation.citations)
    assert all(str(c.document_id) != document_id for c in ctx.retrieval.retrieved_chunks)
    assert ("answer", "stale_access") in counted
    assert ("retrieval", "stale_access") in counted


async def test_unchanged_access_still_hits(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_answer_cache_enabled", False)
    world = await make_world(db_session, monkeypatch)
    peer = await _member(db_session, world)
    monkeypatch.setattr(_KEYS, _same_fingerprint)

    await run_pipeline(db_session, world.principal)
    ctx = await run_pipeline(
        db_session, principal_for(peer, world.organization, OrganizationRole.member)
    )

    assert ctx.cache.retrieval_hit is True
    assert ctx.retrieval.retrieved_chunks
