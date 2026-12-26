"""The organization's token profile: API, isolation, caching, use in a chat run, migration."""

from __future__ import annotations

from importlib import util
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _auth_headers,
    _seed_principal,
    chat_query_client,  # noqa: F401  (fixture)
)

from app.auth.token_codec import create_app_access_token
from app.core import token_profile
from app.core.cache_invalidation import apply_invalidations
from app.core.config import settings
from app.domains.model_provider.services.token_profile_service import organization_token_profile
from app.models.enums import OrganizationRole
from app.models.model_provider_settings import OrgModelProviderChangeLog, OrgModelProviderSettings

URL = "/api/v1/model-provider-settings"
MIGRATION = (
    Path(__file__).resolve().parents[1] / "alembic/versions/20261224_0001_org_token_profile.py"
)


@pytest.fixture(autouse=True)
def _nothing_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_profile, "explicit_settings", lambda: frozenset())
    monkeypatch.setattr(settings, "token_profile", "standard")


async def _headers(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.admin
) -> tuple[dict[str, str], UUID]:
    user, organization, _ = await _seed_principal(db, role=role)
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    return _auth_headers(token=token, organization_id=str(organization.id)), organization.id


@pytest.mark.asyncio
async def test_an_admin_sets_and_clears_the_profile(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, organization_id = await _headers(db_session)
    initial = (await chat_query_client.get(f"{URL}/effective-policy", headers=headers)).json()
    assert initial["token_profile"] == "standard"
    assert initial["token_settings"]["chat_lean_prompt_enabled"] is False
    assert initial["token_settings_held_by_deployment"] == []

    created = await chat_query_client.patch(
        URL, headers=headers, json={"token_profile": "economy", "change_note": "cost"}
    )
    assert created.status_code == 200
    assert created.json()["token_profile"] == "economy"
    # Another field keeps the choice.
    other = await chat_query_client.patch(URL, headers=headers, json={"max_retries": 3})
    assert other.json()["token_profile"] == "economy"
    policy = (await chat_query_client.get(f"{URL}/effective-policy", headers=headers)).json()
    assert policy["token_profile"] == "economy"
    assert policy["token_settings"]["chat_answer_max_output_tokens"] == 2048
    assert await organization_token_profile(db_session, organization_id) == "economy"

    cleared = await chat_query_client.patch(URL, headers=headers, json={"token_profile": "inherit"})
    assert cleared.json()["token_profile"] is None
    assert cleared.json()["max_retries"] == 3
    snapshots = (
        await db_session.scalars(
            sa.select(OrgModelProviderChangeLog.settings_snapshot).order_by(
                OrgModelProviderChangeLog.version_number
            )
        )
    ).all()
    assert [s["token_profile"] for s in snapshots] == ["economy", "economy", None]


@pytest.mark.asyncio
async def test_explicit_deployment_settings_are_reported(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        token_profile, "explicit_settings", lambda: frozenset({"chat_lean_prompt_enabled"})
    )
    headers, _ = await _headers(db_session)
    await chat_query_client.patch(URL, headers=headers, json={"token_profile": "balanced"})
    policy = (await chat_query_client.get(f"{URL}/effective-policy", headers=headers)).json()
    assert policy["token_settings"]["chat_lean_prompt_enabled"] is False
    assert policy["token_settings_held_by_deployment"] == ["chat_lean_prompt_enabled"]


@pytest.mark.asyncio
async def test_the_profile_is_validated_and_needs_an_admin(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, _ = await _headers(db_session)
    invalid = await chat_query_client.patch(URL, headers=headers, json={"token_profile": "tiny"})
    assert invalid.status_code == 422
    member, _ = await _headers(db_session, OrganizationRole.member)
    refused = await chat_query_client.patch(URL, headers=member, json={"token_profile": "economy"})
    assert refused.status_code == 403


@pytest.mark.asyncio
async def test_a_reset_that_keeps_own_keys_only_clears_the_profile(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    headers, organization_id = await _headers(db_session)
    db_session.add(
        OrgModelProviderSettings(
            organization_id=organization_id,
            own_keys_only=True,
            disabled_models=[],
            token_profile="economy",
        )
    )
    await db_session.commit()
    assert (await chat_query_client.delete(URL, headers=headers)).status_code == 204
    assert await organization_token_profile(db_session, organization_id) is None


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_one_organization_never_changes_another(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    first, _ = await _headers(db_session)
    second, second_id = await _headers(db_session)
    await chat_query_client.patch(URL, headers=first, json={"token_profile": "economy"})
    policy = (await chat_query_client.get(f"{URL}/effective-policy", headers=second)).json()
    assert policy["token_profile"] == "standard"
    assert await organization_token_profile(db_session, second_id) is None


@pytest.mark.asyncio
@pytest.mark.isolation
async def test_a_chat_run_uses_its_organizations_profile(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    before = await run_pipeline(db_session, world.principal)
    assert before.config.token_profile == "standard"
    assert before.generation.prompt_layout is None or not before.generation.prompt_layout.cacheable

    db_session.add(
        OrgModelProviderSettings(
            organization_id=world.organization.id, disabled_models=[], token_profile="balanced"
        )
    )
    await db_session.commit()
    await apply_invalidations({"org": {str(world.organization.id)}, "user": set()})
    after = await run_pipeline(db_session, world.principal)
    assert after.config.token_profile == "balanced"
    # Another prompt is another answer: the standard one is not served.
    assert after.cache.answer_hit is None
    request = world.provider.calls[-1][1]
    assert "[c1]" in request.prompt
    assert request.max_tokens == 4096
    assert token_profile.active_profile() == "standard"


def _migration() -> Any:
    spec = util.spec_from_file_location("migration_20261224_0001", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_migration_is_additive_and_reversible() -> None:
    migration = _migration()
    engine = sa.create_engine("sqlite:///:memory:")
    table = "org_model_provider_settings"
    with engine.begin() as connection:
        connection.execute(sa.text(f"CREATE TABLE {table} (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text(f"INSERT INTO {table} VALUES ('a')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            assert connection.scalar(sa.text(f"SELECT token_profile FROM {table}")) is None
            connection.execute(sa.text(f"UPDATE {table} SET token_profile = 'economy'"))
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(sa.text(f"UPDATE {table} SET token_profile = 'tiny'"))
            migration.downgrade()
            columns = {c["name"] for c in sa.inspect(connection).get_columns(table)}
            assert columns == {"id"}
