"""The automation routes with signed-in people of a test organization."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations import executing
from app.auth.token_codec import create_app_access_token
from app.db.session import get_db_session
from app.interfaces.http import automation_access
from app.main import app
from app.models.automation import AutomationRun
from tests.automation_support import NOW, World, make_world, same_session

BASE = "/api/v1/automations"
ADMIN = "/api/v1/admin/automations"


@dataclass
class Api:
    client: AsyncClient
    world: World
    clock: dict[str, datetime] = field(default_factory=lambda: {"now": NOW})

    def headers(self, who: str) -> dict[str, str]:
        token = create_app_access_token(
            subject=self.world.users[who].external_auth_id,
            organization_id=str(self.world.organization_id),
            expires_in_seconds=600,
        )
        return {
            "Authorization": f"Bearer {token}",
            "X-Organization-ID": str(self.world.organization_id),
        }

    async def call(
        self, method: str, path: str, *, who: str = "member", **options: Any
    ) -> Response:
        headers = self.headers(who) | options.pop("headers", {})
        url = path if path.startswith("/api") else f"{BASE}{path}"
        return await self.client.request(method, url, headers=headers, **options)

    async def create(self, *, who: str = "member", key: str | None = None, **body: Any) -> Response:
        payload = {
            "recipe_key": "dates_ahead",
            "name": "Contract dates",
            "schedule": {"kind": "weekly", "weekday": "monday", "timezone": "Europe/Berlin"},
        } | body
        return await self.call(
            "POST", "", who=who, json=payload, headers={"Idempotency-Key": key or uuid4().hex}
        )

    async def execute(self, run_id: str) -> str:
        return await executing.execute(
            run_id=UUID(run_id),
            organization_id=self.world.organization_id,
            session_factory=same_session(self.world.session),
        )

    async def run_of(self, automation_id: str) -> list[AutomationRun]:
        rows = await self.world.session.execute(
            select(AutomationRun)
            .where(AutomationRun.automation_id == UUID(automation_id))
            .execution_options(populate_existing=True)
        )
        return list(rows.scalars().all())


@pytest_asyncio.fixture
async def api(cov_client: AsyncClient, db_session: AsyncSession, broker: Any) -> AsyncIterator[Api]:
    """An organization with an owner, an admin, a member, and a viewer; the clock at ``NOW``."""
    del broker  # turns the feature on
    world = await make_world(db_session, "owner", "admin", "member", "viewer")
    bench = Api(cov_client, world)

    async def session() -> AsyncIterator[AsyncSession]:
        async with same_session(db_session)() as own:
            yield own

    app.dependency_overrides[get_db_session] = session
    app.dependency_overrides[automation_access.now] = lambda: bench.clock["now"]
    yield bench


def code_of(response: Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]
