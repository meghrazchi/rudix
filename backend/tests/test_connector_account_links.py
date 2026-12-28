"""Members link their own account: one sign-in, bound to the person, nothing kept but an id."""

from tests.cov_http3_support import seed_principal, seed_user

# isort: split
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.core.config import settings
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.services.account_link_rules import tenant_of
from app.domains.connectors.services.account_link_sign_in import AccountLinkError
from app.domains.connectors.services.oauth_lifecycle import OAuthStateValidationError
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.models.connector import ConnectorConnection
from app.models.connector_access import ExternalPrincipal
from app.models.connector_account_link import ConnectorAccountLink
from app.models.enums import OrganizationRole
from tests.account_link_support import (
    BASE,
    CLIENT,
    CONNECTION_TOKEN,
    MEMBER_REFRESH,
    MEMBER_TOKEN,
    OAUTH,
    Demo,
    audits,
    code_of,
    database_text,
    finish,
    link,
    query_of,
    start,
    stored_links,
)

pytest_plugins = ["tests.cov_http3_support", "tests.account_link_support"]
member_role = OrganizationRole.member


# --- success -----------------------------------------------------------------------------------


async def test_link_list_and_unlink(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, caplog: pytest.LogCaptureFixture
) -> None:
    admin, org, _ = await seed_principal(db_session)
    ann, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=admin.id)

    listed = (await cov_client.get(f"{BASE}/account-links", headers=headers)).json()
    source = {
        "connection_id": str(connection.id),
        "display_name": "Demo source",
        "provider_key": "demo",
        "provider_name": "Demo",
        "linked_at": None,
        "matched_by_email": False,
        "can_link": True,
    }
    assert listed == {"items": [source], "sees_everything": False}

    with capture_logs() as events, caplog.at_level(logging.DEBUG):
        started = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
        url = started.json()["authorization_url"]
        query = query_of(url)
        assert url.startswith("https://acme.demo.test/authorize?")
        assert (query["scope"], query["client_id"], query["prompt"]) == ("who", "cid", "consent")
        # The address of the connections, so the operator registers nothing new.
        assert query["redirect_uri"].endswith("/api/v1/connectors/oauth/callback")
        assert query["code_challenge_method"] == "S256" and query["code_challenge"]
        done = await finish(cov_client, headers, query["state"])
    assert done.status_code == 200, done.text
    assert done.json() == {"connection_id": str(connection.id)}

    [form] = demo.forms("/token")
    assert (form["code"], form["scope"], form["state"]) == ("code-1", "who", query["state"])
    assert form["redirect_uri"] == query["redirect_uri"] and form["code_verifier"]
    [asked] = demo.adapter.read
    assert asked["credential"]["access_token"] == MEMBER_TOKEN
    assert asked["credential"]["host"] == "acme", "asked at the host of this connection"
    # Both tokens go back at once, and nothing of them stays.
    assert {f["token"] for f in demo.forms("/revoke")} == {MEMBER_TOKEN, MEMBER_REFRESH}
    everything = await database_text(db_session) + f"{events}{caplog.text}{done.text}"
    for secret in (MEMBER_TOKEN, MEMBER_REFRESH, CONNECTION_TOKEN, query["state"], "code-1"):
        assert secret not in everything

    assert await stored_links(db_session) == [(ann.id, "u-ann")]
    [item] = (await cov_client.get(f"{BASE}/account-links", headers=headers)).json()["items"]
    assert item["linked_at"] and item["can_link"] is False
    again = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(again) == (409, "already_linked")

    for _ in range(2):
        gone = await cov_client.delete(f"{BASE}/{connection.id}/account-link", headers=headers)
        assert gone.status_code == 204
    assert await stored_links(db_session) == []
    assert await audits(db_session) == [
        ("connector.account.linked", {"provider_key": "demo"}),
        ("connector.account.unlinked", {"provider_key": "demo"}),
    ]


async def test_values_of_the_source_fill_the_addresses(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Such as the tenant of Microsoft; and a provider without scopes, proof key or revocation."""
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    demo.oauth = OAUTH.model_copy(update={"use_pkce": False, "exchange_sends": ()})
    demo.link = ProviderAccountLink(
        authorization_endpoint="https://login.demo.test/{tenant}/authorize",
        token_endpoint="https://login.demo.test/{tenant}/token",
        endpoint_params={"tenant": "[a-z]+"},
        authorization_params={},
    )
    demo.adapter.values = {"tenant": "blue"}
    registered = "https://api.example.test/registered"
    demo.clients = [CLIENT.model_copy(update={"redirect_uri": registered})]
    connection = await demo.connect(db_session, organization_id=org.id)
    started = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    url = started.json()["authorization_url"]
    assert url.startswith("https://login.demo.test/blue/authorize?")
    query = query_of(url)
    assert set(query) == {"response_type", "client_id", "redirect_uri", "state"}
    assert query["redirect_uri"] == registered
    assert (await finish(cov_client, headers, query["state"])).status_code == 200
    assert demo.requests[0].url.path == "/blue/token"
    assert "code_verifier" not in demo.forms("/blue/token")[0]

    # The source names no usable tenant, or does not answer.
    await cov_client.delete(f"{BASE}/{connection.id}/account-link", headers=headers)
    demo.adapter.values = {"tenant": "evil.example/"}
    answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(answer) == (409, "not_offered")
    demo.adapter.values_error = ConnectorProviderUnavailableError("down")
    answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(answer) == (502, "source_unavailable")


# --- one account, one member -------------------------------------------------------------------


async def test_a_second_member_gets_a_plain_refusal(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    ann, ann_headers = await seed_user(db_session, org, member_role)
    bob, bob_headers = await seed_user(db_session, org, member_role)
    one = await demo.connect(db_session, organization_id=org.id)
    two = await demo.connect(db_session, organization_id=org.id, name="Another")
    assert (await link(cov_client, ann_headers, one.id)).status_code == 200
    refused = await link(cov_client, bob_headers, one.id)
    assert code_of(refused) == (409, "account_taken")
    assert str(ann.id) not in refused.text and str(ann.email) not in refused.text
    # The rule is per connection.
    assert (await link(cov_client, bob_headers, two.id)).status_code == 200
    assert sorted(await stored_links(db_session)) == sorted([(ann.id, "u-ann"), (bob.id, "u-ann")])
    # What Bob sees is about Bob only.
    items = (await cov_client.get(f"{BASE}/account-links", headers=bob_headers)).json()["items"]
    assert [(i["display_name"], i["can_link"]) for i in items] == [
        ("Another", False),
        ("Demo source", True),
    ]


async def test_two_sign_ins_of_one_member_leave_one_link(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    states = [await start(cov_client, headers, connection.id) for _ in range(2)]
    assert (await finish(cov_client, headers, states[0])).status_code == 200
    demo.adapter.account = "u-other"
    assert code_of(await finish(cov_client, headers, states[1])) == (409, "already_linked")
    assert [account for _, account in await stored_links(db_session)] == ["u-ann"]


# --- the state ---------------------------------------------------------------------------------


async def test_a_state_works_once_for_its_member_and_not_for_long(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    ann, headers = await seed_user(db_session, org, member_role)
    _, bob_headers = await seed_user(db_session, org, member_role)
    _, _, foreign_headers = await seed_principal(db_session, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    invalid = (400, "invalid_state")

    # Somebody else cannot finish it, here or in another organization.
    state = await start(cov_client, headers, connection.id)
    assert code_of(await finish(cov_client, foreign_headers, state)) == invalid
    state = await start(cov_client, headers, connection.id)
    assert code_of(await finish(cov_client, bob_headers, state)) == invalid
    assert code_of(await finish(cov_client, headers, state)) == invalid, "used up by the attempt"
    assert demo.requests == [], "no code reaches the source"

    state = await start(cov_client, headers, connection.id)
    assert (await finish(cov_client, headers, state)).status_code == 200
    await db_session.execute(delete(ConnectorAccountLink))
    assert code_of(await finish(cov_client, headers, state)) == invalid, "used once"
    assert code_of(await finish(cov_client, headers, "link_unknown")) == invalid

    asked = len(demo.requests)
    state = await start(cov_client, headers, connection.id)
    late = datetime.now(UTC) + timedelta(minutes=11)
    with pytest.raises(AccountLinkError) as error:
        await demo.service().complete(
            db_session,
            organization_id=org.id,
            user_id=ann.id,
            state=state,
            code="code-1",
            now=late,
        )
    assert error.value.code == "invalid_state"
    assert len(demo.requests) == asked and await stored_links(db_session) == []


async def test_link_and_connect_sign_ins_cannot_be_mixed_up(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    admin, org, admin_headers = await seed_principal(db_session)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=admin.id)
    connect = await demo.lifecycle.begin_connect(
        db_session,
        organization_id=org.id,
        provider_key="demo",
        redirect_uri="https://api.example.test/callback",
        user_id=admin.id,
        connection_id=connection.id,
        config={"host": "acme"},
    )
    await db_session.commit()
    assert code_of(await finish(cov_client, admin_headers, connect.state)) == (
        400,
        "invalid_state",
    )
    state = await start(cov_client, admin_headers, connection.id)
    # Also with the prefix that decides where the browser goes cut off or added.
    for value in (state, state.removeprefix("link_")):
        with pytest.raises(OAuthStateValidationError):
            await demo.lifecycle.complete_callback_public(db_session, state=value, code="code-1")
    answer = await cov_client.post(
        f"{BASE}/oauth/callback", headers=admin_headers, json={"state": state, "code": "code-1"}
    )
    assert answer.status_code == 400
    assert demo.requests == [] and await stored_links(db_session) == []
    assert (await finish(cov_client, admin_headers, state)).status_code == 200


async def test_the_callback_only_hands_over_to_the_page_of_the_member(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    page = f"{str(settings.frontend_base_url).rstrip('/')}/user/profile"
    url = f"{BASE}/oauth/callback"
    answer = await cov_client.get(url, params={"state": "link_x", "code": "a&b"})
    assert answer.status_code == 302
    assert answer.headers["location"] == f"{page}#link_state=link_x&link_code=a%26b"
    assert answer.headers["cache-control"] == "no-store"
    answer = await cov_client.get(url, params={"state": "link_x", "error": "access_denied"})
    assert answer.headers["location"] == f"{page}#link_state=link_x"
    assert demo.requests == []


def test_a_source_without_a_sign_in_has_no_tenant() -> None:
    key = next(r for r in default_provider_registry.list() if r.oauth is None)
    assert tenant_of(key, {"host": "acme"}) == {}


# --- who may, and where ------------------------------------------------------------------------


async def test_other_organizations_and_unknown_connections_look_the_same(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    connection = await demo.connect(db_session, organization_id=org.id)
    _, _, foreign = await seed_principal(db_session, member_role)
    for target in (connection.id, uuid4()):
        url = f"{BASE}/{target}/account-link"
        assert code_of(await cov_client.post(url, headers=foreign)) == (
            404,
            "connection_not_found",
        )
        assert code_of(await cov_client.delete(url, headers=foreign)) == (
            404,
            "connection_not_found",
        )
    listed = await cov_client.get(f"{BASE}/account-links", headers=foreign)
    assert listed.json()["items"] == []


async def test_an_organization_without_sources(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, member_role)
    listed = await cov_client.get(f"{BASE}/account-links", headers=headers)
    assert listed.json() == {"items": [], "sees_everything": False}
    assert (await cov_client.get(f"{BASE}/account-links")).status_code == 401


@pytest.mark.parametrize("case", ["open", "record_only", "revoked", "no_app", "no_hook"])
async def test_only_offered_where_it_helps(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, case: str
) -> None:
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    policy = case if case in ("open", "record_only") else "enforced"
    connection = await demo.connect(db_session, organization_id=org.id, policy=policy)
    if case == "revoked":
        await db_session.execute(update(ConnectorConnection).values(status="revoked"))
        await db_session.commit()
    if case == "no_app":
        demo.clients = []
    if case == "no_hook":
        demo.link = None
    listed = await cov_client.get(f"{BASE}/account-links", headers=headers)
    assert listed.json()["items"] == []
    answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
    assert code_of(answer) == (409, "not_offered")


async def test_owners_and_the_person_who_connected(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    """Where one account has one permission, their sign-in would end the sync."""
    _, org, admin = await seed_principal(db_session)
    creator, creator_headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=creator.id)
    url = f"{BASE}/account-links"
    listed = (await cov_client.get(url, headers=admin)).json()
    assert listed["sees_everything"] is True and len(listed["items"]) == 1
    demo.link = ProviderAccountLink(scopes=("who",), shares_grant=True)
    for headers in (admin, creator_headers):
        assert (await cov_client.get(url, headers=headers)).json()["items"] == []
        answer = await cov_client.post(f"{BASE}/{connection.id}/account-link", headers=headers)
        assert code_of(answer) == (409, "not_needed")
    _, other = await seed_user(db_session, org, member_role)
    assert (await link(cov_client, other, connection.id)).status_code == 200


async def test_a_known_address_needs_no_link(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    _, org, _ = await seed_principal(db_session)
    ann, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    db_session.add(
        ExternalPrincipal(
            organization_id=org.id,
            connection_id=connection.id,
            kind="user",
            provider_id="u-ann",
            email=str(ann.email).lower(),
        )
    )
    await db_session.commit()
    [item] = (await cov_client.get(f"{BASE}/account-links", headers=headers)).json()["items"]
    assert item["matched_by_email"] is True


async def test_keys_and_service_accounts_are_no_persons(
    cov_client: AsyncClient, demo: Demo
) -> None:
    from app.auth.dependencies import get_current_principal
    from app.auth.models import AuthenticatedPrincipal
    from app.main import app

    base = {"user_id": str(uuid4()), "organization_id": str(uuid4()), "roles": ["member"]}
    for more in ({"auth_provider": "app", "api_key_id": "k"}, {"auth_provider": "service_account"}):
        app.dependency_overrides[get_current_principal] = lambda more=more: AuthenticatedPrincipal(
            **base, **more
        )
        answer = await cov_client.get(f"{BASE}/account-links")
        assert answer.status_code == 403
