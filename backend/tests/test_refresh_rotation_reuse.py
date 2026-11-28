"""A refresh whose rotation matches no row is a reuse (B2-02; both dialects).

``tests/test_refresh_rotation_race_pg.py`` races two real requests on PostgreSQL. This test
reaches the same branch on any database: the row is rotated by "another request" between
the handler's read and its conditional update.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from mfa_support import API, mfa_client, seed_member, seed_session_row  # noqa: F401
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session_repository import AuthSessionRepository
from app.models.auth_session import AuthRefreshSession
from app.models.usage import AuditLog

pytestmark = [pytest.mark.asyncio]


async def test_rotation_that_lost_the_race_answers_reuse_and_revokes_everything(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    _, refresh = await seed_session_row(db_session, user, user.organization_id)
    other_access, _ = await seed_session_row(db_session, user, user.organization_id)
    original = AuthSessionRepository.update_last_used

    async def _rotated_meanwhile(
        self: AuthSessionRepository, session: AsyncSession, **kwargs: Any
    ) -> int:
        await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.refresh_token_hash == kwargs["refresh_token_hash"])
            .values(revoked_at=datetime.now(UTC), revoked_reason="rotated")
        )
        return await original(self, session, **kwargs)

    monkeypatch.setattr(AuthSessionRepository, "update_last_used", _rotated_meanwhile)
    response = await mfa_client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Refresh token reuse detected"
    rows = (
        (
            await db_session.execute(
                select(AuthRefreshSession)
                .where(AuthRefreshSession.user_id == user.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2 and all(row.revoked_at is not None for row in rows)
    actions = (
        (await db_session.execute(select(AuditLog.action).where(AuditLog.user_id == user.id)))
        .scalars()
        .all()
    )
    assert "auth.token.reuse_detected" in actions
    assert other_access
