"""Sign-in, sign-out, choosing sources, and two customers of one provider at the same time."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select, text

from app.domains.connectors.services.key_sign_in import KeySignInError
from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.models.connector import ConnectorConnection
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.world import World

ALL = sorted(SIMULATIONS)
pytestmark = pytest.mark.timeout(60)


@pytest.mark.parametrize("key", ALL)
async def test_two_customers_at_the_same_time(world: World, key: str) -> None:
    tenants = [await world.connect(SIMULATIONS[key](name)) for name in ("alpha", "beta")]
    runs = [await world.queue(tenant) for tenant in tenants]
    results = await asyncio.gather(
        *(world.work(tenant, run) for tenant, run in zip(tenants, runs, strict=True))
    )
    assert [result.status for result in results] == ["completed", "completed"]
    tenants[1].service.new()
    for tenant, other in zip(tenants, ("beta", "alpha"), strict=True):
        await world.sync_ok(tenant, full=True)
        await world.check(tenant)
        everything = str(await world.held(tenant))
        assert other not in everything, f"data of {other} at {tenant.service.name}"


@pytest.mark.parametrize("key", ALL)
async def test_sign_in_and_sign_out(world: World, key: str) -> None:
    """``connect`` checks the address, scopes, state, PKCE, and the code exchange, or the key."""
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    async with world.sessions() as session:
        credential = await world.engine.repository.get_current_credential(
            session, organization_id=tenant.org_id, connection_id=tenant.connection_id
        )
        assert credential is not None
        decrypted = world.engine.credential_vault.decrypt(credential)
        for name, value in service.sign_in.keeps.items():
            assert decrypted[name] == value, name
        for table in ("connector_credentials", "connector_connections", "connector_oauth_states"):
            rows = str((await session.execute(text(f"SELECT * FROM {table}"))).all())
            assert not any(secret in rows for secret in service.secrets()), table
            assert "simulated-placeholder" not in rows
    async with world.sessions() as session, session.begin():
        await world.lifecycle.disconnect(
            session, organization_id=tenant.org_id, connection_id=tenant.connection_id
        )
    revoke = service.sign_in.revoke
    assert tuple(service.auth.revoked) == (revoke.gives_back if revoke else ())


@pytest.mark.parametrize("key", ALL)
async def test_refused_code_makes_no_connection(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    with pytest.raises((OAuthLifecycleError, KeySignInError), match=r"rejected|refused"):
        await world.connect(service, code="code-alpha-guessed")
    async with world.sessions() as session:
        assert (await session.scalars(select(ConnectorConnection))).all() == []


@pytest.mark.parametrize(
    "key", [key for key in ALL if default_provider_registry.require(key).source_field]
)
async def test_sources_to_choose_from(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    field = default_provider_registry.require(key).source_field
    assert field is not None
    found: list[str] = []
    cursor = None
    for _ in range(20):
        async with world.sessions() as session:
            page = await world.setup.sources(
                session,
                organization_id=tenant.org_id,
                connection_id=tenant.connection_id,
                lifecycle=world.lifecycle,
                query=None,
                cursor=cursor,
                page_size=2,
            )
        found += [source.provider_source_id for source in page.sources]
        if (cursor := page.next_cursor) is None:
            break
    assert cursor is None, "the list of sources does not end"
    assert set(service.settings[field]) <= set(found)
