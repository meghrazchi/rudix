"""SCIM email uniqueness at write time (1.0.0, B1).

``email_taken`` is checked before the write, so a concurrent request can claim the address in
between. These tests simulate that race by letting the check pass while another user already
holds the address: the unique index then refuses the write, and the service answers
``ScimConflict`` (``409 uniqueness``) instead of letting ``IntegrityError`` escape. The
PostgreSQL race with two real sessions is in ``test_scim_email_race_pg.py``.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.scim.services import scim_service as scim_module
from app.domains.scim.services.scim_service import ScimConflict, SCIMService
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]


async def _seed(db_session: AsyncSession) -> tuple[OrgSCIMConfig, User, User]:
    org = Organization(name="SCIM conflict", slug=f"scim-conflict-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    config = OrgSCIMConfig(
        organization_id=org.id, enabled=True, token_hash=uuid4().hex, token_hint="abcd"
    )
    db_session.add(config)
    users = []
    for index in range(2):
        user = User(
            organization_id=org.id,
            external_auth_id=f"scim-conflict-{uuid4().hex[:8]}",
            email=f"conflict-{index}-{uuid4().hex[:8]}@scim.example",
            display_name=f"User {index}",
            provisioned_by="scim",
        )
        db_session.add(user)
        await db_session.flush()
        db_session.add(
            OrganizationMember(
                organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
            )
        )
        users.append(user)
    await db_session.commit()
    return config, users[0], users[1]


@pytest.fixture
def check_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pre-write check misses the concurrent claim (as in the race)."""

    async def _free(self: SCIMService, db: AsyncSession, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(SCIMService, "email_taken", _free)


async def test_update_to_a_claimed_email_is_a_conflict(
    db_session: AsyncSession, check_passes: None
) -> None:
    config, first, second = await _seed(db_session)
    ids, expected = [first.id, second.id], sorted([first.email, second.email])
    with pytest.raises(ScimConflict):
        await SCIMService().update_user(
            db_session,
            user=second,
            display_name="Renamed",
            is_active=True,
            config=config,
            email=first.email.upper(),
        )
    # The savepoint kept the transaction usable: the session can still read and write.
    await db_session.rollback()
    emails = (await db_session.execute(select(User.email).where(User.id.in_(ids)))).scalars()
    assert sorted(emails) == expected


async def test_provision_of_a_claimed_email_is_a_conflict(
    db_session: AsyncSession, check_passes: None
) -> None:
    config, first, _ = await _seed(db_session)
    claimed = first.email
    other_org = Organization(name="Other", slug=f"scim-other-{uuid4().hex[:8]}")
    db_session.add(other_org)
    await db_session.commit()
    with pytest.raises(ScimConflict):
        await SCIMService().provision_user(
            db_session,
            organization_id=other_org.id,
            scim_external_id="ext-1",
            email=claimed,
            display_name=None,
            is_active=True,
            config=config,
        )
    await db_session.rollback()
    count = len((await db_session.execute(select(User.id).where(User.email == claimed))).all())
    assert count == 1


async def test_other_integrity_errors_are_not_masked(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(db_session)

    async def _fail(*args: Any, **kwargs: Any) -> None:
        raise IntegrityError("UPDATE users", {}, Exception("violates check ck_users_other"))

    monkeypatch.setattr(db_session, "flush", _fail)
    with pytest.raises(IntegrityError):
        await scim_module._flush_email_change(db_session, lambda: None)
    monkeypatch.undo()
    await db_session.rollback()


def test_email_unique_violation_detection() -> None:
    def _error(message: str) -> IntegrityError:
        return IntegrityError("stmt", {}, Exception(message))

    assert scim_module._is_email_unique_violation(
        _error('duplicate key value violates unique constraint "uq_users_email"')
    )
    assert scim_module._is_email_unique_violation(_error("UNIQUE constraint failed: users.email"))
    assert not scim_module._is_email_unique_violation(
        _error('duplicate key value violates unique constraint "uq_users_external_auth_id"')
    )
