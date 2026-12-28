"""Emails about SCIM changes: off by default, and only for what really changed."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.email.account import queue
from tests.account_email_support import kinds, published  # noqa: F401 - fixture
from tests.test_scim_api import (
    _seed_member,
    _seed_owner,
    _seed_scim_config,
    scim_client,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.asyncio
USERS = "/api/v1/scim/v2/Users"


@pytest.fixture
def direct(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(queue, "_publish", calls.append)
    return calls


def _patch(path: str, value: Any) -> dict[str, Any]:
    return {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "replace", "path": path, "value": value}],
    }


@pytest.mark.parametrize("enabled", [False, True])
async def test_changes_through_scim(
    scim_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    direct: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
) -> None:
    if enabled:  # the default is off
        monkeypatch.setattr(settings, "email_scim_account_notices", True)
    _, org = await _seed_owner(db_session)
    member = await _seed_member(db_session, org)
    old_address, user_id = member.email, str(member.id)
    _, token = await _seed_scim_config(db_session, org)
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{USERS}/{user_id}"

    created = await scim_client.post(
        USERS, headers=headers, json={"userName": "new@scimtest.com", "active": True}
    )
    assert created.status_code == 201
    assert published == []

    for body in (_patch("active", False), _patch("active", False), _patch("active", True)):
        assert (await scim_client.patch(url, headers=headers, json=body)).status_code == 200
    replaced = await scim_client.put(
        url, headers=headers, json={"userName": "moved@scimtest.com", "active": True}
    )
    assert replaced.status_code == 200
    assert (await scim_client.delete(url, headers=headers)).status_code == 204

    if not enabled:
        assert published == [] and direct == []
        return
    assert kinds(published) == [
        "account_deactivated",
        "account_reactivated",
        "email_changed",
        "member_removed",
    ]
    assert {call["user_id"] for call in published} == {user_id}
    # The old address hears about it too; it is not stored any more, so the task carries it.
    assert kinds(direct) == ["email_changed_old"]
    assert direct[0]["recipient"]["email"] == old_address
    assert old_address not in str(published)
