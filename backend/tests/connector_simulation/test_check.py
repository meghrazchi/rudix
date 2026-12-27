"""The "Check connection" button: what it says about every provider on good and bad days."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.domains.connectors.services.connection_check import CheckStep, ConnectionCheckService
from app.models.connector import ExternalItem
from app.models.document import Document
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.wire import Fault, fault_reply
from tests.connector_simulation.world import Tenant, World

ALL = sorted(SIMULATIONS)
pytestmark = pytest.mark.timeout(60)


async def check(world: World, tenant: Tenant) -> dict[str, CheckStep]:
    async with world.sessions() as session:
        steps = await ConnectionCheckService(world.setup).check(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            lifecycle=world.lifecycle,
        )
        await session.commit()
    assert [step.name for step in steps] == ["sign_in", "list", "read"]
    said = " ".join(step.message for step in steps)
    assert not any(secret in said for secret in tenant.service.secrets())
    assert tenant.service.name not in said
    async with world.sessions() as session:
        for table in (ExternalItem, Document):
            stored = await session.scalar(select(func.count()).select_from(table))
            assert stored == 0, "a check stores nothing"
    return {step.name: step for step in steps}


@pytest.mark.parametrize("key", ALL)
async def test_healthy_connection(world: World, key: str) -> None:
    tenant = await world.connect(SIMULATIONS[key]("alpha"))
    before = len(world.internet.calls)
    steps = await check(world, tenant)
    assert (steps["sign_in"].status, steps["list"].status) == ("ok", "ok"), steps
    assert steps["list"].code == "items_found"
    assert steps["read"].status in ("ok", "skipped"), steps
    assert len(world.internet.calls) - before <= 25, "a check asks for a few things only"


@pytest.mark.parametrize("key", ALL)
async def test_revoked_access(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    service.auth.end_access()
    steps = await check(world, tenant)
    failed = next(step for step in steps.values() if step.status == "failed")
    assert failed.code == "auth_error", steps


@pytest.mark.parametrize("kind", ["503", "timeout", "html", "drip"])
@pytest.mark.parametrize("key", ALL)
async def test_service_in_trouble(world: World, key: str, kind: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [Fault(fault_reply(kind), service.is_signed_in, times=1000)]
    steps = await check(world, tenant)
    assert steps["sign_in"].status == "ok"
    assert steps["list"].status == "failed", steps
    assert steps["list"].code in ("source_unavailable", "source_timeout"), steps
    assert steps["read"].status == "skipped"


@pytest.mark.parametrize(
    "key", [key for key in ALL if "rate_limit" not in SIMULATIONS[key].unsupported]
)
async def test_busy_service(world: World, key: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [
        Fault(lambda call, clock: service.rate_limited(600), service.is_signed_in, times=1000)
    ]
    steps = await check(world, tenant)
    assert (steps["list"].status, steps["list"].code) == ("failed", "rate_limit"), steps
