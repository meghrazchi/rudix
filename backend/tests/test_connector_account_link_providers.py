"""Which account signed in, per provider: a person of the connected tenant, or nobody."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.basecamp.adapter import BasecampAdapter
from app.domains.connectors.providers.bitbucket.adapter import BitbucketAdapter
from app.domains.connectors.providers.box.adapter import BoxConnectorAdapter
from app.domains.connectors.providers.confluence.adapter import ConfluenceConnectorAdapter
from app.domains.connectors.providers.dropbox.adapter import DropboxAdapter
from app.domains.connectors.providers.github.adapter import GitHubAdapter
from app.domains.connectors.providers.gitlab.adapter import GitLabAdapter
from app.domains.connectors.providers.jira.adapter import JiraConnectorAdapter
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.providers.microsoft_teams.adapter import MicrosoftTeamsAdapter
from app.domains.connectors.providers.miro.adapter import MiroConnectorAdapter
from app.domains.connectors.providers.monday.adapter import MondayConnectorAdapter
from app.domains.connectors.providers.salesforce.adapter import SalesforceConnectorAdapter
from app.domains.connectors.providers.servicenow.adapter import ServiceNowConnectorAdapter
from app.domains.connectors.providers.slack.adapter import SlackConnectorAdapter
from app.domains.connectors.providers.zendesk.adapter import ZendeskConnectorAdapter
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services import sync_engine
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.interfaces.http.connectors import _app_scopes, _provider_summary

ADAPTERS = dict(sync_engine.default_sync_adapter_registry._adapters)
TOKEN = "member-token"
TENANT = "11111111-2222-3333-4444-555555555555"
SITE = {"id": TENANT, "url": "https://acme.atlassian.net", "scopes": ["read:jira-work"]}

# Provider -> (adapter, settings of the connection, address asked, answer, account id,
# answers that name nobody).
CASES: dict[str, tuple[Any, dict[str, Any], str, dict[str, Any], str, list[dict[str, Any]]]] = {
    "github": (
        GitHubAdapter,
        {},
        "https://api.github.com/user",
        {"id": 1001, "type": "User", "login": "ann"},
        "1001",
        [{"type": "Bot"}, {"type": "Organization"}, {"id": "1001"}, {"id": None}, {"id": 0}],
    ),
    "gitlab": (
        GitLabAdapter,
        {},
        "https://gitlab.com/api/v4/user",
        {"id": 1001, "state": "active", "bot": False, "locked": False},
        "1001",
        [{"state": "blocked"}, {"bot": True}, {"locked": True}, {"id": None}, {"id": 0}],
    ),
    "jira": (
        JiraConnectorAdapter,
        {
            "cloud_id": SITE["id"],
            "site_url": SITE["url"],
            "accessible_resources": [SITE],
            "project_keys": ["DEV"],
        },
        f"https://api.atlassian.com/ex/jira/{TENANT}/rest/api/3/myself",
        {"accountId": "557058:ann", "accountType": "atlassian", "active": True},
        "557058:ann",
        [{"accountType": "app"}, {"accountType": "customer"}, {"active": False}, {"accountId": 5}],
    ),
    "confluence": (
        ConfluenceConnectorAdapter,
        {
            "cloud_id": "another site",
            "accessible_resources": [{**SITE, "scopes": ["read:confluence-content.all"]}],
            "space_keys": ["acme.atlassian.net/DOC"],
        },
        f"https://api.atlassian.com/ex/confluence/{TENANT}/wiki/rest/api/user/current",
        {"accountId": "557058:ann", "accountType": "atlassian"},
        "557058:ann",
        [{"accountType": "app"}, {"accountType": None}, {"accountId": 5}, {"accountId": ""}],
    ),
    "microsoft-teams": (
        MicrosoftTeamsAdapter,
        {},
        "https://graph.microsoft.com/v1.0/me?$select=id",
        {"id": "ann-object-id"},
        "ann-object-id",
        [{"id": None}],
    ),
    "microsoft-sharepoint-onedrive": (
        MicrosoftSharePointOneDriveConnectorAdapter,
        {},
        "https://graph.microsoft.com/v1.0/me",
        {"id": "ann-object-id"},
        "ann-object-id",
        [{"id": None}],
    ),
    "slack": (
        SlackConnectorAdapter,
        {"team_id": "T1"},
        "https://slack.com/api/openid.connect.userInfo",
        {"ok": True, "https://slack.com/user_id": "U1", "https://slack.com/team_id": "T1"},
        "U1",
        [{"https://slack.com/team_id": "T2"}, {"https://slack.com/user_id": None}],
    ),
    "zendesk": (
        ZendeskConnectorAdapter,
        {"subdomain": "acme"},
        "https://acme.zendesk.com/api/v2/users/me",
        {"user": {"id": 1001, "role": "agent", "active": True, "suspended": False}},
        "1001",
        [
            {"user": None},
            {"user": {"id": None, "role": "end-user", "active": True, "suspended": False}},
            {"user": {"id": 1001, "role": "admin", "active": True, "suspended": True}},
        ],
    ),
    "box": (
        BoxConnectorAdapter,
        {},
        "https://api.box.com/2.0/users/me?fields=type%2Cid%2Cstatus",
        {"type": "user", "id": "1001", "status": "active"},
        "1001",
        [{"type": "group"}, {"status": "inactive"}, {"id": "2"}],
    ),
    "dropbox": (
        DropboxAdapter,
        {},
        "https://api.dropboxapi.com/2/users/get_current_account",
        {"account_id": "dbid:ann", "disabled": False},
        "dbid:ann",
        [{"disabled": True}],
    ),
    "bitbucket": (
        BitbucketAdapter,
        {},
        "https://api.bitbucket.org/2.0/user",
        {"type": "user", "uuid": f"{{{TENANT}}}", "account_status": "active"},
        TENANT,
        [{"type": "team"}, {"type": "app_user"}, {"account_status": "closed"}, {"uuid": "ann"}],
    ),
    "miro": (
        MiroConnectorAdapter,
        {"team_id": "77"},
        "https://api.miro.com/v1/oauth-token",
        {"team": {"id": "77"}, "user": {"id": "1001"}},
        "1001",
        [{"team": {"id": "78"}}, {"team": None}, {"user": None}, {"user": {"id": None}}],
    ),
    "monday": (
        MondayConnectorAdapter,
        {"monday_account_id": "77"},
        "https://api.monday.com/v2",
        {"data": {"me": {"id": "1001", "status": "ACTIVE", "account": {"id": "77"}}}},
        "1001",
        [
            {"data": {"me": None}},
            {"data": {"me": {"id": "1001", "status": "INACTIVE", "account": {"id": "77"}}}},
            {"data": {"me": {"id": "1001", "status": "ACTIVE", "account": {"id": "78"}}}},
            {"data": {"me": {"id": "1001", "status": "ACTIVE", "account": None}}},
        ],
    ),
    "servicenow": (
        ServiceNowConnectorAdapter,
        {"instance": "acme"},
        "https://acme.service-now.com/api/now/v2/table/sys_user",
        {"result": [{"sys_id": "a" * 32, "active": "true", "web_service_access_only": "false"}]},
        "a" * 32,
        [
            {"result": []},
            {"result": [{"sys_id": "a" * 32, "active": "false"}]},
            {"result": [{"sys_id": "", "active": "true"}]},
            {"result": [{"sys_id": "a" * 32, "active": "true", "web_service_access_only": "true"}]},
            {"result": [{"sys_id": "a" * 32, "active": "true"}] * 2},
        ],
    ),
    "basecamp": (
        BasecampAdapter,
        {"projects": ["900/77"]},
        "https://3.basecampapi.com/900/my/profile.json",
        {"id": 1001, "personable_type": "User"},
        "1001",
        [{"personable_type": "Agent"}, {"id": "1001"}, {"id": None}],
    ),
}


def _served(
    answer: dict[str, Any], seen: list[httpx.Request], *, total: str = "1"
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=answer, headers={"X-Total-Count": total})

    return httpx.MockTransport(handle)


async def _read(
    make: Callable[..., ConnectorProviderAdapter],
    transport: httpx.MockTransport,
    settings: dict[str, Any],
) -> str | None:
    return await make(transport=transport).read_own_account(
        decrypted_credential={**settings, "access_token": TOKEN}, sign_in={}
    )


@pytest.mark.parametrize("key", sorted(CASES))
async def test_one_call_names_the_person(key: str) -> None:
    make, settings, address, answer, account, nobody = CASES[key]
    seen: list[httpx.Request] = []
    assert await _read(make, _served(answer, seen), settings) == account
    [request] = seen
    assert str(request.url).startswith(address) or str(request.url.copy_with(query=None)) == address
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    for change in nobody:
        assert await _read(make, _served({**answer, **change}, []), settings) is None


async def test_servicenow_names_nobody_when_the_query_was_not_applied() -> None:
    make, settings, _, answer, _, _ = CASES["servicenow"]
    seen: list[httpx.Request] = []
    assert await _read(make, _served(answer, seen, total="250"), settings) is None
    query = seen[0].url.params
    assert query["sysparm_query"] == "sys_id=javascript:gs.getUserID()^active=true"


async def test_monday_asks_for_nothing_else() -> None:
    make, settings, _, answer, _, _ = CASES["monday"]
    seen: list[httpx.Request] = []
    await _read(make, _served(answer, seen), settings)
    assert (
        json.loads(seen[0].content)["query"]
        == "query OwnAccount { me { id status account { id } } }"
    )


async def test_monday_names_the_account_of_the_connection() -> None:
    make, _, _, answer, _, _ = CASES["monday"]
    credential = {"access_token": TOKEN}
    adapter = make(transport=_served(answer, []))
    values = await adapter.account_link_values(decrypted_credential=credential)
    assert values == {"monday_account_id": "77"}
    # A connection that does not say which account it reads matches nobody.
    assert await _read(make, _served(answer, []), {}) is None
    nobody = make(transport=_served({"data": {"me": None}}, []))
    values = await nobody.account_link_values(decrypted_credential=credential)
    assert values == {"monday_account_id": ""}
    oauth = default_provider_registry.require("monday").oauth
    assert oauth is not None and oauth.connected_account is not None
    assert oauth.connected_account.fields == {"monday_account_id": "data.me.account.id"}


async def test_slack_needs_to_know_its_workspace() -> None:
    make, _, _, answer, _, _ = CASES["slack"]
    assert await _read(make, _served(answer, []), {}) is None


async def test_the_salesforce_sign_in_itself_names_the_person() -> None:
    adapter = SalesforceConnectorAdapter()
    here = "https://acme.my.salesforce.com"
    org, user = "00D" + "A" * 15, "005" + "B" * 15
    good = {
        "instance_url": here,
        "account_id": f"https://login.salesforce.com/id/{org}/{user}",
    }

    async def read(settings: dict[str, Any], **changes: Any) -> str | None:
        return await adapter.read_own_account(
            decrypted_credential={**settings, "access_token": TOKEN}, sign_in={**good, **changes}
        )

    assert await read({"instance_url": here}) == user
    assert await read({"instance_url": "https://other.my.salesforce.com"}) is None
    assert await read({}, instance_url=None) is None, "an unknown org is not the same org"
    for account in (None, f"https://x.test/id/{org}/{org}", f"https://x.test/{user}"):
        assert await read({"instance_url": here}, account_id=account) is None


@pytest.mark.parametrize("key", ["microsoft-teams", "microsoft-sharepoint-onedrive"])
async def test_microsoft_names_the_tenant_of_the_connection(key: str) -> None:
    make = CASES[key][0]
    answer = {"value": [{"id": TENANT, "verifiedDomains": []}]}
    adapter = make(transport=_served(answer, []))
    values = await adapter.account_link_values(decrypted_credential={"access_token": TOKEN})
    assert values == {"tenant": TENANT}
    registration = default_provider_registry.require(key)
    assert registration.oauth is not None and registration.account_link is not None
    oauth = registration.account_link.oauth(registration.oauth)
    for endpoint in (oauth.authorization_endpoint, oauth.token_endpoint):
        assert f"/{TENANT}/oauth2/v2.0/" in oauth.resolve_endpoint(endpoint, values)
        with pytest.raises(ValueError):
            oauth.resolve_endpoint(endpoint, {"tenant": "common"})
    adapter = make(transport=_served({"value": []}, []))
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.account_link_values(decrypted_credential={"access_token": TOKEN})


# --- every provider ----------------------------------------------------------------------------


def _implements(adapter: ConnectorProviderAdapter) -> bool:
    return type(adapter).read_own_account is not ConnectorProviderAdapter.read_own_account


def test_the_two_parts_of_the_hook_come_together() -> None:
    declared = {
        key for key in ADAPTERS if default_provider_registry.require(key).account_link is not None
    }
    assert declared == {key for key, adapter in ADAPTERS.items() if _implements(adapter)}
    assert declared == {*CASES, "salesforce"}
    for key in declared:
        registration = default_provider_registry.require(key)
        assert registration.reports_access, f"{key}: without readers a link opens nothing"
        assert registration.oauth is not None


@pytest.mark.parametrize("key", [*sorted(CASES), "salesforce"])
def test_a_member_is_asked_for_little(key: str) -> None:
    registration: ProviderRegistration = default_provider_registry.require(key)
    assert registration.account_link is not None and registration.oauth is not None
    scopes = registration.account_link.scopes
    assert len(scopes) <= (2 if key == "monday" else 1)
    assert not {"offline_access", "refresh_token", "api"} & set(scopes), "no lasting permission"
    params = registration.account_link.oauth(registration.oauth).additional_authorization_params
    assert params.get("token_access_type") != "offline"
    shown = _provider_summary(registration).app_scopes
    assert set(scopes) <= set(shown), "the operator reads in the guide what to set on the app"
    assert len(shown) == len(set(shown))


async def test_a_provider_without_the_hook() -> None:
    adapter = FakeProviderAdapter()
    assert await adapter.account_link_values(decrypted_credential={}) == {}
    assert await adapter.read_own_account(decrypted_credential={}, sign_in={}) is None
    keyed = next(r for r in default_provider_registry.list() if r.oauth is None)
    assert _app_scopes(keyed) == []
    with pytest.raises(ConnectorAuthError):
        await GitHubAdapter().read_own_account(decrypted_credential={}, sign_in={})
