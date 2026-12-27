"""A scope the operator defined in ServiceNow (REST API Auth Scope) is accepted, no other."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import Service
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)
_OWN = "rudix_table_read"


def _answering(key: str, scope: str) -> Service:
    service = SIMULATIONS[key]("alpha")
    service.auth.spec = replace(service.auth.spec, answer=lambda: {"scope": scope})
    return service


async def test_named_scope_signs_in_and_survives_a_refresh(world: World) -> None:
    world.name_token_scopes("servicenow", [_OWN])
    service = _answering("servicenow", _OWN)
    tenant = await world.connect(service)
    service.auth.expire()
    await world.sync_ok(tenant)
    assert service.auth.refreshes == 1
    await world.check(tenant)


@pytest.mark.parametrize("named", [[], ["another_scope"]])
async def test_a_scope_nobody_named_is_refused(world: World, named: list[str]) -> None:
    world.name_token_scopes("servicenow", named)
    with pytest.raises(OAuthLifecycleError, match="not allowed for servicenow"):
        await world.connect(_answering("servicenow", _OWN))


async def test_other_providers_stay_strict(world: World) -> None:
    world.name_token_scopes("jira", ["write:jira-work"])
    service = SIMULATIONS["jira"]("alpha")
    granted = " ".join((*service.sign_in.scopes, "write:jira-work"))
    with pytest.raises(OAuthLifecycleError, match="not allowed for jira"):
        await world.connect(_answering("jira", granted))
