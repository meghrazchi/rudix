from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.test_team_invitations_http_cov import (
    BASE,
    _admin,
    _h,
    _invitation,
    _invited_user,
    client,
    published,
)

__all__ = ["client", "published"]


@pytest.mark.asyncio
async def test_resending_an_invitation_sent_by_a_member_still_emails_the_invitee(
    client: AsyncClient, db_session: AsyncSession, published: list[dict[str, Any]]
) -> None:
    admin, org = await _admin(db_session)
    invited = await _invited_user(db_session, org, "invited-by@example.com")
    _, inv = await _invitation(
        db_session,
        org,
        email="invited-by@example.com",
        invited_by_user_id=admin.id,
        last_sent_at=datetime.now(UTC) - timedelta(days=1),
    )

    response = await client.post(f"{BASE}/{inv.id}/resend", headers=_h(admin, org))
    assert response.status_code == 200, response.text
    assert [call["user_id"] for call in published] == [str(invited.id)]
    assert published[0]["organization_id"] == str(org.id)
    await db_session.refresh(inv)
    assert inv.resend_count == 1
    assert inv.invited_by_user_id == admin.id
