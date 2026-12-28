"""Who and which account cannot be linked, and which sources a member may link at."""

from tests.cov_http3_support import seed_principal, seed_user

# isort: split
from typing import Any
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.providers.monday.registration import REGISTRATION as MONDAY
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import ConnectedAccountRequest
from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)
from app.models.authorization import ResourceAccessDeny
from app.models.connector import ConnectorConnection
from app.models.connector_access import ExternalItemAccess
from app.models.connector_credential import ConnectorCredential
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from tests.account_link_support import (
    BASE,
    OAUTH,
    Demo,
    code_of,
    finish,
    link,
    start,
    stored_links,
)
from tests.test_oauth_http_client_cov import _patch_transport

pytest_plugins = ["tests.cov_http3_support", "tests.account_link_support"]
member_role, admin_role = OrganizationRole.member, OrganizationRole.admin
GRANT = ProviderAccountLink(scopes=("who",), shares_grant=True)
LIST = f"{BASE}/account-links"


async def _sign_in_again(
    session: AsyncSession, demo: Demo, connection: ConnectorConnection, user_id: UUID
) -> None:
    started = await demo.lifecycle.begin_connect(
        session,
        organization_id=connection.organization_id,
        provider_key="demo",
        redirect_uri="https://api.example.test/callback",
        user_id=user_id,
        connection_id=connection.id,
        config={"host": "acme"},
    )
    demo.token_answer = lambda _: httpx.Response(200, json={"access_token": "again"})
    await demo.lifecycle.complete_callback_public(session, state=started.state, code="c")
    demo.token_answer = None
    await session.commit()


async def test_the_person_of_the_latest_sign_in_cannot_link(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    demo.link = GRANT
    _, org, _ = await seed_principal(db_session)
    creator, _ = await seed_user(db_session, org, admin_role)
    eve, headers = await seed_user(db_session, org, admin_role)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=creator.id)
    await _sign_in_again(db_session, demo, connection, eve.id)
    await db_session.execute(
        update(OrganizationMember)
        .where(OrganizationMember.user_id == eve.id)
        .values(role=member_role.value)
    )
    await db_session.commit()
    assert (await cov_client.get(LIST, headers=headers)).json()["items"] == []
    answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(answer) == (409, "not_needed")
    assert demo.forms("/revoke") == []


async def test_people_of_other_connections_of_the_provider_cannot_link(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    demo.link = GRANT
    admin, org, _ = await seed_principal(db_session)
    eve, headers = await seed_user(db_session, org, member_role)
    hers = await demo.connect(db_session, organization_id=org.id, user_id=eve.id, name="Hers")
    other = await demo.connect(db_session, organization_id=org.id, name="Other")
    third = await demo.connect(db_session, organization_id=org.id, name="Third")
    assert (await cov_client.get(LIST, headers=headers)).json()["items"] == []
    answer = await cov_client.post(f"{BASE}/{other.id}/account-link", headers=headers)
    assert code_of(answer) == (409, "not_needed")
    # A disconnected source has no permission left that could end.
    await demo.lifecycle.disconnect(
        db_session, organization_id=org.id, connection_id=hers.id, user_id=admin.id
    )
    await db_session.commit()
    assert len((await cov_client.get(LIST, headers=headers)).json()["items"]) == 2
    assert (await link(cov_client, headers, third.id)).status_code == 200


async def test_somebody_who_connects_during_the_sign_in_is_refused(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    demo.link = GRANT
    _, org, _ = await seed_principal(db_session)
    eve, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    state = await start(cov_client, headers, connection.id)
    await _sign_in_again(db_session, demo, connection, eve.id)
    asked = len(demo.requests)
    assert code_of(await finish(cov_client, headers, state)) == (409, "not_needed")
    assert len(demo.requests) == asked, "the provider is not asked"


@pytest.mark.parametrize(
    ("connected", "answer", "given_back"),
    [
        ("u-sync", 200, True),
        ("u-ann", 409, False),
        # Not known: the link is fine, and the token is only forgotten.
        (None, 200, False),
        (ConnectorAuthError("ended"), 200, False),
    ],
)
async def test_the_account_of_a_connection_is_left_alone(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    demo: Demo,
    connected: Any,
    answer: int,
    given_back: bool,
) -> None:
    demo.link, demo.adapter.connected = GRANT, connected
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    await demo.connect(db_session, organization_id=org.id, name="Another")
    connection = await demo.connect(db_session, organization_id=org.id)
    finished = await link(cov_client, headers, connection.id)
    assert finished.status_code == answer
    if answer == 409:
        assert code_of(finished) == (409, "not_needed")
    assert len(await stored_links(db_session)) == (answer == 200)
    assert bool(demo.forms("/revoke")) is given_back


async def test_a_token_of_an_unknown_account_is_not_given_back(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    demo.link, demo.adapter.account = GRANT, None
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    assert code_of(await link(cov_client, headers, connection.id)) == (409, "account_not_usable")
    assert demo.forms("/revoke") == []


async def test_a_blocked_source_is_not_shown(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    bob, headers = await seed_user(db_session, org, member_role)
    linked = await demo.connect(db_session, organization_id=org.id, name="Linked")
    hidden = await demo.connect(db_session, organization_id=org.id, name="Hidden")
    assert (await link(cov_client, headers, linked.id)).status_code == 200
    for connection in (linked, hidden):
        db_session.add(
            ResourceAccessDeny(
                organization_id=org.id,
                principal_type="user",
                principal_value=str(bob.id),
                user_id=bob.id,
                resource_type="connector",
                resource_id=str(connection.id),
                action="read_only",
                status="active",
            )
        )
    await db_session.commit()
    items = (await cov_client.get(LIST, headers=headers)).json()["items"]
    assert [item["display_name"] for item in items] == ["Linked"], "it can still be removed"
    refused = await cov_client.post(f"{BASE}/{hidden.id}/account-link", headers=headers)
    assert code_of(refused) == (404, "connection_not_found")
    url = f"{BASE}/{linked.id}/account-link"
    assert (await cov_client.delete(url, headers=headers)).status_code == 204
    assert (await cov_client.get(LIST, headers=headers)).json()["items"] == []


@pytest.mark.parametrize("error", [ConnectorAuthError("a"), ConnectorPermissionError("p")])
async def test_a_source_that_refuses_the_connection_is_unavailable(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, error: Exception
) -> None:
    demo.link, demo.adapter.values_error = GRANT, error
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(answer) == (502, "source_unavailable")


@pytest.mark.parametrize(("tenant", "links"), [("t-1", 1), ("t-2", 0), (None, 0)])
async def test_the_account_is_read_after_each_sign_in(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, tenant: str | None, links: int
) -> None:
    request = ConnectedAccountRequest(
        endpoint="https://acme.demo.test/me", fields={"demo_tenant": "tenant.id"}
    )
    demo.oauth = OAUTH.model_copy(update={"connected_account": request})
    admin, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    await _sign_in_again(db_session, demo, connection, admin.id)
    assert (await link(cov_client, headers, connection.id)).status_code == 200
    demo.tenant = tenant
    await _sign_in_again(db_session, demo, connection, admin.id)
    assert len(await stored_links(db_session)) == links
    kept = await db_session.scalar(
        select(ConnectorCredential.metadata_json).where(ConnectorCredential.is_current.is_(True))
    )
    assert kept["demo_tenant"] == (tenant or "")
    assert kept["signed_in_by"] == str(admin.id) and kept["projects"] == ["one"]
    assert await db_session.scalar(select(func.count(ExternalItemAccess.id))) == 0


async def test_a_sign_in_works_when_the_account_cannot_be_read(
    demo: Demo,
) -> None:
    request = ConnectedAccountRequest(
        endpoint="https://acme.demo.test/me", fields={"demo_tenant": "tenant.id"}
    )
    demo.oauth = OAUTH.model_copy(update={"connected_account": request})
    lifecycle = demo.lifecycle

    class Refusing:
        async def fetch_connected_account(self, **_: Any) -> dict[str, str]:
            raise OAuthLifecycleError("no")

    lifecycle.token_client = Refusing()  # type: ignore[assignment]
    found = await lifecycle._fetch_connected_account(provider_key="demo", access_token="t")
    assert found == {"demo_tenant": ""}


async def test_monday_is_asked_which_account_it_is(demo: Demo) -> None:
    assert MONDAY.oauth is not None and MONDAY.oauth.connected_account is not None
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": {"me": {"account": {"id": 77}}}})

    client = demo.lifecycle.token_client
    with pytest.MonkeyPatch.context() as patch:
        _patch_transport(patch, answer)
        found = await client.fetch_connected_account(  # type: ignore[union-attr]
            access_token="new", request=MONDAY.oauth.connected_account
        )
        assert found == {"monday_account_id": "77"}
        _patch_transport(patch, lambda _: httpx.Response(500))
        with pytest.raises(OAuthLifecycleError):
            await client.fetch_connected_account(  # type: ignore[union-attr]
                access_token="new", request=MONDAY.oauth.connected_account
            )
    assert (seen[0].method, str(seen[0].url)) == ("POST", "https://api.monday.com/v2")
    assert seen[0].headers["Authorization"] == "Bearer new"
    assert seen[0].headers["API-Version"] == "2026-10"
