from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OrganizationRole
from app.models.user import User
from tests.test_access_debugger_f324 import (
    _add_member,
    _headers,
    _seed_org,
    debugger_client,
)

__all__ = ["debugger_client"]

URL = "/api/v1/admin/access-debugger/simulate"


@pytest.mark.asyncio
async def test_simulation_rejects_a_malformed_subject_id(
    debugger_client: AsyncClient, db_session: AsyncSession
) -> None:
    admin_user, org = await _seed_org(db_session, role=OrganizationRole.admin)
    resp = await debugger_client.post(
        URL,
        json={"subject_user_id": "not-a-uuid", "resource_type": "document", "action": "view"},
        headers=_headers(admin_user, org),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "subject_user_id must be a valid UUID"


@pytest.mark.asyncio
async def test_simulation_requires_the_subject_user_row_to_exist(
    debugger_client: AsyncClient, db_session: AsyncSession
) -> None:
    admin_user, org = await _seed_org(db_session, role=OrganizationRole.admin)
    subject = await _add_member(db_session, org)
    # the membership outlives the user row (a Core delete skips the ORM cascade)
    await db_session.execute(delete(User).where(User.id == subject.id))
    await db_session.commit()

    resp = await debugger_client.post(
        URL,
        json={
            "subject_user_id": str(subject.id),
            "resource_type": "document",
            "action": "view",
        },
        headers=_headers(admin_user, org),
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Subject user not found"


@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason=(
        "BUG app/interfaces/http/admin_access_debugger.py:472-473 maps a malformed resource_id "
        "to resource_uuid=None, but the raw string is still passed to batch_get_explicit_grants "
        "which binds it to a UUID column and raises ValueError (unhandled 500)"
    ),
)
@pytest.mark.asyncio
async def test_simulation_ignores_a_malformed_resource_id_instead_of_failing(
    debugger_client: AsyncClient, db_session: AsyncSession
) -> None:
    admin_user, org = await _seed_org(db_session, role=OrganizationRole.admin)
    subject = await _add_member(db_session, org)
    resp = await debugger_client.post(
        URL,
        json={
            "subject_user_id": str(subject.id),
            "resource_type": "document",
            "action": "view",
            "resource_id": "definitely-not-a-uuid",
        },
        headers=_headers(admin_user, org),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["subject_user_id"] == str(subject.id)
