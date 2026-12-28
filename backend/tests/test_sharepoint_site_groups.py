"""Members of the groups of a SharePoint site, and where the token for them may go."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import ConnectorOAuthClientSettings, settings
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.site_groups import (
    site_address,
    tenant_hosts,
)
from app.domains.connectors.schemas.access import AccessPrincipal
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorRateLimitError,
)
from tests.test_sharepoint_adapter_cov import _Graph, _install

ANN, BEN, STAFF = (f"{n * 8}-0000-4000-8000-000000000000" for n in "abc")
HOST = "contoso.sharepoint.com"
TOKEN = "/common/oauth2/v2.0/token"
USERS = "/sites/team/_api/web/sitegroups(5)/users"
MEMBERS = f"/groups/{STAFF}/transitiveMembers/microsoft.graph.user"
CLAIM = "c:0o.c|federateddirectoryclaimprovider|"
CRED = {"access_token": "graph-token", "refresh_token": "placeholder"}
GROUP = "site-group:d1:5"


def _user(user_id: str = ANN, **more: Any) -> dict[str, Any]:
    entra = {"NameId": user_id, "NameIdIssuer": "urn:federation:microsoftonline"}
    login = "i:0#.f|membership|ann@x.test"
    return {"PrincipalType": 1, "LoginName": login, "AadObjectId": entra, **more}


def _group(login: str = f"{CLAIM}{STAFF}", kind: int = 4) -> dict[str, Any]:
    return {"PrincipalType": kind, "LoginName": login}


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> _Graph:
    client = ConnectorOAuthClientSettings(
        provider_key="microsoft-sharepoint-onedrive", client_id="app", client_secret="placeholder"
    )
    monkeypatch.setattr(settings, "connector_oauth_clients", [client])
    drive = {"sharepointIds": {"siteUrl": f"https://{HOST}/sites/team"}}
    return _install(
        monkeypatch,
        {
            "/drives/d1": drive,
            "/drives/d2": drive,
            "/sites/root": {"siteCollection": {"hostname": HOST}},
            TOKEN: {"access_token": "site-token", "token_type": "Bearer", "expires_in": 3600},
            USERS: {"value": [_user()]},
            "/organization": {"value": [{"id": "t", "verifiedDomains": [{"name": "x.test"}]}]},
            "/users": {
                "value": [{"id": ANN, "mail": "ann@x.test", "userPrincipalName": "ann@x.test"}]
            },
            MEMBERS: {"value": [{"id": BEN}]},
        },
    )


async def _read(*group_ids: str, **credential: Any) -> dict[str, set[str]]:
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    found = await adapter.fetch_group_members(
        group_ids=list(group_ids or [GROUP]), decrypted_credential={**CRED, **credential}
    )
    return {group.group_id: {member.provider_id for member in group.members} for group in found}


def _asked(graph: _Graph, path: str) -> list[httpx.Request]:
    return [r for r in graph.requests if r.url.path.removeprefix("/v1.0") == path]


async def test_people_and_whole_groups_are_members(graph: _Graph) -> None:
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    graph.routes[USERS] = {"value": [_user(ANN.upper()), _group()]}
    [found] = await adapter.fetch_group_members(group_ids=[GROUP], decrypted_credential=CRED)
    assert set(found.members) == {
        AccessPrincipal.user(ANN, "ann@x.test"),
        AccessPrincipal.user(BEN, email_ended=True),
    }
    # Each host gets its own token, and only that.
    [ask] = _asked(graph, TOKEN)
    form = parse_qs(ask.content.decode())
    assert form["scope"] == [f"https://{HOST}/AllSites.Read"]
    assert form["refresh_token"] == ["placeholder"]
    for request in graph.requests:
        if request.url.path != TOKEN:
            token = "site-token" if request.url.host == HOST else "graph-token"
            assert request.headers["authorization"] == f"Bearer {token}"
    [users] = _asked(graph, USERS)
    assert users.headers["accept"] == "application/json;odata=nometadata"


@pytest.mark.parametrize(
    "row",
    [
        # A name that somebody else can have today, or an account outside Entra.
        _user(AadObjectId=None),
        _user(AadObjectId="text"),
        _user("not an id"),
        _user(AadObjectId={"NameId": ANN, "NameIdIssuer": "urn:other"}),
        _user(IsShareByEmailGuestUser=True),
        _group(f"{CLAIM}{STAFF}_o"),
        _group("c:0(.s|true"),
        _group("c:0-.f|rolemanager|spo-grid-all-users/tenant"),
        _group(kind=8),
        _group(kind=1),
        {},
    ],
)
async def test_what_is_not_clearly_a_member_opens_nothing(
    graph: _Graph, row: dict[str, Any]
) -> None:
    graph.routes[USERS] = {"value": [row]}
    assert await _read() == {GROUP: set()}


async def test_a_security_group_counts_and_pages_are_followed(graph: _Graph) -> None:
    following = f"https://{HOST}{USERS}?$skiptoken=2"
    pages = [
        {"value": [_group(f"c:0t.c|tenant|{STAFF.upper()}")], "odata.nextLink": following},
        {"value": [_user()]},
    ]
    graph.routes[USERS] = [httpx.Response(200, json=page) for page in pages]
    assert await _read() == {GROUP: {ANN, BEN}}


async def test_a_link_to_another_host_gets_no_token(graph: _Graph) -> None:
    away = "https://fabrikam.sharepoint.com/next"
    graph.routes[USERS] = {"value": [_user()], "odata.nextLink": away}
    assert await _read() == {}
    assert all(request.url.host != "fabrikam.sharepoint.com" for request in graph.requests)


async def test_one_answer_serves_all_groups(graph: _Graph) -> None:
    graph.routes[USERS.replace("(5)", "(6)")] = {"value": [_group()]}
    found = await _read(GROUP, "site-group:d1:6", "site-group:d2:5", STAFF, "site-group:d1:x")
    everyone = {GROUP: {ANN}, "site-group:d1:6": {BEN}, "site-group:d2:5": {ANN}, STAFF: {BEN}}
    assert found == everyone
    assert [len(_asked(graph, path)) for path in (TOKEN, "/sites/root", "/drives/d1", MEMBERS)] == [
        1,
        1,
        1,
        1,
    ]


async def test_without_the_consent_the_group_stays_unread(graph: _Graph) -> None:
    refused = {"error": "invalid_grant", "error_description": "AADSTS65001"}
    graph.routes[TOKEN] = httpx.Response(400, json=refused)
    assert await _read(GROUP, "site-group:d2:5", STAFF) == {STAFF: {BEN}}
    assert len(_asked(graph, TOKEN)) == 1, "the answer is the same for every group"
    assert _asked(graph, USERS) == []


@pytest.mark.parametrize("status", [401, 403, 500])
async def test_a_refusal_or_an_outage_leaves_the_group_out(graph: _Graph, status: int) -> None:
    graph.routes[USERS] = httpx.Response(status)
    assert await _read() == {}


async def test_a_deleted_group_has_nobody(graph: _Graph) -> None:
    del graph.routes[USERS]
    assert await _read() == {GROUP: set()}


async def test_a_rate_limit_is_passed_on(graph: _Graph) -> None:
    graph.routes[USERS] = httpx.Response(429, headers={"retry-after": "7"})
    with pytest.raises(ConnectorRateLimitError):
        await _read()


async def test_a_sign_in_that_does_not_answer_leaves_the_group_out(graph: _Graph) -> None:
    graph.routes[TOKEN] = httpx.Response(503)
    assert await _read() == {}


async def test_a_credential_without_refresh_token_asks_nobody(graph: _Graph) -> None:
    assert await _read(refresh_token=None) == {}
    assert _asked(graph, TOKEN) == []


async def test_a_group_inside_without_an_answer_keeps_the_stored_members(graph: _Graph) -> None:
    graph.routes[USERS] = {"value": [_user(), _group()]}
    graph.routes[MEMBERS] = httpx.Response(500)
    assert await _read() == {}
    # Refused for good: those who are members themselves still count.
    graph.routes[MEMBERS] = httpx.Response(403)
    assert await _read() == {GROUP: {ANN}}


@pytest.mark.parametrize(
    "routes",
    [
        {"/drives/d1": {}},
        {"/drives/d1": {"sharepointIds": {"siteUrl": "https://fabrikam.sharepoint.com/sites/t"}}},
        {"/drives/d1": {"sharepointIds": {"siteUrl": "https://sharepoint.example.test/sites/t"}}},
        {"/sites/root": {}},
        {"/sites/root": {"siteCollection": {"hostname": "contoso.example.test"}}},
    ],
)
async def test_only_the_host_of_the_tenant_gets_a_token(
    graph: _Graph, routes: dict[str, Any]
) -> None:
    graph.routes |= routes
    assert await _read() == {}
    assert _asked(graph, TOKEN) == []
    assert {request.url.host for request in graph.requests} == {"graph.microsoft.com"}


async def test_onedrive_has_its_own_host(graph: _Graph) -> None:
    address = "https://contoso-my.sharepoint.com/personal/ann_x_test"
    graph.routes["/drives/d1"] = {"sharepointIds": {"siteUrl": address}}
    graph.routes["/personal/ann_x_test/_api/web/sitegroups(5)/users"] = {"value": [_user()]}
    assert await _read() == {GROUP: {ANN}}
    form = parse_qs(_asked(graph, TOKEN)[0].content.decode())
    assert form["scope"] == ["https://contoso-my.sharepoint.com/AllSites.Read"]


@pytest.mark.parametrize(
    "address",
    [
        None,
        "",
        f"http://{HOST}/sites/team",
        f"https://{HOST}:444/sites/team",
        f"https://user@{HOST}/sites/team",
        f"https://{HOST}.example.test/sites/team",
        f"https://example.test/{HOST}",
        f"https://a.{HOST}/",
        "https://sharepoint.com/",
        f"https://{HOST}/sites/team?x=1",
        f"https://{HOST}/sites/team#x",
        f"https://{HOST}/sites/../team",
        f"https://{HOST}/sites/%2e%2e/team",
        f"https://{HOST}/sites/a%2Fb",
        f"https://{HOST}/sites/a%5Cb",
        "https://[broken/",
    ],
)
def test_only_a_plain_address_of_sharepoint_is_used(address: Any) -> None:
    with pytest.raises(ConnectorContentError):
        site_address(address)


def test_addresses_and_hosts() -> None:
    assert site_address(f"https://{HOST.upper()}/sites/Our%20team/") == (HOST, "/sites/Our%20team")
    assert site_address(f"https://{HOST}") == (HOST, "")
    assert tenant_hosts({"hostname": HOST.upper()}) == {HOST, "contoso-my.sharepoint.com"}
    for unknown in (None, {}, {"hostname": f"{HOST}.example.test"}):
        with pytest.raises(ConnectorContentError):
            tenant_hosts(unknown)
