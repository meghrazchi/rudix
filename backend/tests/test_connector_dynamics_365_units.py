"""Dynamics 365 connector: disabled business units, unclear privileges, and very large teams."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.dynamics_365.directory import GLOBAL, LOCAL
from tests.connector_simulation.wire import Call
from tests.test_connector_dynamics_365_support import Environment, on, rows


@pytest.fixture
def env() -> Environment:
    return Environment()


async def readers(env: Environment, item: str) -> set[str]:
    """People who read a published article, worked out anew."""
    items, _ = await env.full()
    access = items[item].access
    assert access is not None
    env.forget()
    groups = await env.members(*(reader.provider_id for reader in access.readers))
    return set().union(*groups.values())


def unit(number: str, above: str | None, disabled: bool = False) -> dict[str, Any]:
    return {"businessunitid": number, "_parentbusinessunitid_value": above, "isdisabled": disabled}


async def test_units_below_a_disabled_one_are_disabled_too(env: Environment) -> None:
    service = env.service
    assert service.vera in await readers(env, service.open_article)
    env.replies = [
        on(
            "/businessunits",
            rows(unit(service.root, None, disabled=True), unit(service.west, service.root)),
        )
    ]
    assert not await readers(env, service.open_article)


async def test_a_team_of_a_disabled_unit_gives_nothing(env: Environment) -> None:
    service = env.service
    other = service.guid(90)
    team = {
        "teamid": service.team,
        "teamtype": 0,
        "_businessunitid_value": other,
        "teamroles_association": [{"roleid": service.all_role}],
        "teammembership_association": [{"systemuserid": service.nils}],
    }
    units = [unit(service.root, None), unit(service.west, service.root)]
    env.replies = [
        on("/teams", rows(team)),
        on("/businessunits", rows(*units, unit(other, service.root))),
    ]
    assert service.nils in await readers(env, service.open_article)
    env.replies[1] = on("/businessunits", rows(*units, unit(other, service.root, disabled=True)))
    found = await readers(env, service.open_article)
    assert service.nils not in found and service.vera in found


@pytest.mark.parametrize(
    "unclear",
    [{"recordfilterid": "33333333-3333-3333-3333-333333333333"}, {"privilegedepthmask": 16}],
)
async def test_an_unclear_role_is_not_replaced_by_its_root(
    env: Environment, unclear: dict[str, Any]
) -> None:
    """The copy of a role in a unit has its own row; a root without a filter says nothing."""
    service = env.service
    root = service.guid(91)
    role = {"_businessunitid_value": service.root, "isinherited": 0}
    privilege = {
        "privilegeid": service.guid(50),
        "privilegedepthmask": GLOBAL,
        "recordfilterid": None,
    }
    env.replies = [
        on(
            "/roles",
            rows(
                {**role, "roleid": service.all_role, "_parentrootroleid_value": root},
                {**role, "roleid": root, "_parentrootroleid_value": root},
            ),
        ),
        on(
            "/roleprivilegescollection",
            rows(
                {**privilege, "roleid": root},
                {**privilege, "roleid": service.all_role, **unclear},
            ),
        ),
    ]
    assert service.vera not in await readers(env, service.open_article)


async def test_two_rows_of_one_privilege_give_the_smaller_depth(env: Environment) -> None:
    service = env.service
    row = {
        "roleid": service.all_role,
        "privilegeid": service.guid(50),
        "recordfilterid": None,
    }
    for depths in ((LOCAL, GLOBAL), (GLOBAL, LOCAL)):
        both = [{**row, "privilegedepthmask": depth} for depth in depths]
        env.replies = [on("/roleprivilegescollection", rows(*both))]
        groups = f"knowledge:{'0' * 16}:-:org"
        await env.members(groups)
        view = env.adapter._views.get(env.credential, "view")
        assert view is not None
        assert view.directory.depths[service.all_role, service.guid(50)] == LOCAL
        env.forget()


async def test_teams_too_large_for_one_answer_come_in_small_pages(env: Environment) -> None:
    asked: list[str] = []

    def large(call: Call) -> httpx.Response | None:
        if not call.path.endswith("/teams"):
            return None
        asked.append(call.headers["prefer"])
        if "maxpagesize=100" not in asked[-1]:
            return None
        return httpx.Response(200, content=b" " * (20 * 1024 * 1024 + 1))

    env.replies = [large]
    await env.members("a")
    assert asked == ["odata.maxpagesize=100", "odata.maxpagesize=10"]
