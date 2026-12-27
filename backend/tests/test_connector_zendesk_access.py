"""Zendesk connector: who can read what, HTTP errors, and settings."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.zendesk import client as client_module
from app.domains.connectors.providers.zendesk.access import (
    Reach,
    agent_reach,
    article_access,
    in_segment,
    reads_group,
    ticket_access,
    verified_email,
)
from app.domains.connectors.providers.zendesk.adapter import ZendeskConnectorAdapter
from app.domains.connectors.providers.zendesk.client import next_after, records, zendesk_client
from app.domains.connectors.providers.zendesk.config import parse_settings
from app.domains.connectors.providers.zendesk.normalizer import (
    Scope,
    article_item,
    html_to_text,
    ticket_text,
    ticket_title,
    timestamp,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_zendesk_support import article, credential


def test_article_access() -> None:
    assert article_access({"user_segment_id": None}).mode is ItemAccessMode.public_in_source
    several = article_access({"user_segment_id": 7, "user_segment_ids": [7, 8]})
    assert [r.provider_id for r in several.readers] == ["segment:7", "segment:8"]
    for unclear in ({}, {"user_segment_ids": []}, {"user_segment_id": "7"}):
        assert article_access(unclear) == ItemAccess.unknown()
    assert article_access({"user_segment_id": None, "user_segment_ids": ["x"]}) == (
        ItemAccess.unknown()
    )


def test_ticket_access() -> None:
    assert ticket_access({}, None) == ItemAccess.unknown()
    ann = AccessPrincipal.user("1", "ann@example.com")
    access = ticket_access({"group_id": 5}, ann)
    assert access.mode is ItemAccessMode.restricted
    assert [r.provider_id for r in access.readers] == ["ticket-group:5", "1"]
    assert [r.provider_id for r in ticket_access({"group_id": None}, None).readers] == [
        "ticket-group:none"
    ]


def _role(**configuration: Any) -> dict[object, dict[str, Any]]:
    return {3: {"configuration": configuration}}


def test_agent_reach_takes_the_stricter_rule() -> None:
    assert agent_reach({}, {}) is Reach.none
    assert agent_reach({"ticket_restriction": None}, {}) is Reach.all
    assert agent_reach({"ticket_restriction": "groups"}, {}) is Reach.groups
    assert agent_reach({"ticket_restriction": "assigned"}, {}) is Reach.none
    agent = {"ticket_restriction": None, "custom_role_id": 3}
    public = "within-groups-and-public-groups"
    assert agent_reach(agent, _role(ticket_access="all")) is Reach.all
    assert agent_reach(agent, _role(ticket_access=public)) is Reach.groups_public
    assert agent_reach(agent, _role(ticket_access="assigned-only")) is Reach.none
    within = _role(ticket_access="all", groups_ticket_access="within-groups")
    assert agent_reach(agent, within) is Reach.groups
    selected = _role(ticket_access="all", groups_ticket_access="selected-groups")
    assert agent_reach(agent, selected) is Reach.none
    brands = _role(ticket_access="all", brands_ticket_access="selected-brands")
    assert agent_reach(agent, brands) is Reach.none
    assert agent_reach(agent, {}) is Reach.none


def test_reads_group() -> None:
    agent = {"role": "agent"}
    assert reads_group({"role": "admin"}, Reach.none, member=False, public_group=False)
    assert reads_group(agent, Reach.groups, member=True, public_group=False)
    assert not reads_group(agent, Reach.none, member=True, public_group=True)
    assert not reads_group(agent, Reach.all, member=False, public_group=False)
    assert reads_group(agent, Reach.all, member=False, public_group=True)
    assert not reads_group(agent, Reach.groups, member=False, public_group=True)


def test_segments() -> None:
    user = {"id": 1, "tags": ["vip", "de"], "organization_id": 4}

    def matches(members: set[object] | None = None, **segment: Any) -> bool:
        return in_segment(user, {"user_type": "staff", **segment}, members or set())

    assert matches()
    assert not in_segment(user, {"user_type": "something-new"}, set())
    assert matches(added_user_ids=[1], tags=["other"])
    assert not matches(added_user_ids=[2])  # only the people added by hand
    assert matches(tags=["vip"], or_tags=["de", "fr"], organization_ids=[4])
    assert not matches(tags=["vip", "boss"])
    assert not matches(or_tags=["fr"])
    assert not matches(organization_ids=[5])
    assert matches({1}, group_ids=[5])
    assert not matches({2}, group_ids=[5])


def test_only_a_verified_primary_address_is_given() -> None:
    def identity(**extra: Any) -> dict[str, Any]:
        base = {"user_id": 1, "type": "email", "primary": True, "value": "a@example.com"}
        return {**base, **extra}

    assert verified_email(1, [identity(verification_method="sso")]) == "a@example.com"
    assert verified_email(1, [identity(verified=True)]) == "a@example.com"
    for weak in (
        identity(verification_method="low", verified=True),
        identity(),
        identity(verified=True, primary=False),
        identity(verified=True, user_id=2),
        identity(verified=True, type="twitter"),
        identity(verified=True, value=5),
    ):
        assert verified_email(1, [weak]) is None


def _staff(number: int, role: str = "agent", **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "role": role,
        "active": True,
        "suspended": False,
        "ticket_restriction": None,
        **extra,
    }


class Desk:
    def __init__(self) -> None:
        self.answers: dict[str, Any] = {
            "/api/v2/users": {
                "users": [
                    _staff(1, "admin"),
                    _staff(2),
                    _staff(3, ticket_restriction="groups", tags=["x"]),
                    _staff(4, custom_role_id=3),
                    _staff(5, suspended=True),
                    _staff(6, "end-user"),
                ],
                "identities": [],
                "meta": {"has_more": False},
            },
            "/api/v2/custom_roles": {
                "custom_roles": [{"id": 3, "configuration": {"ticket_access": "all"}}]
            },
            "/api/v2/groups/5": {"group": {"is_public": True}},
            "/api/v2/groups/6": {"group": {"is_public": False}},
            "/api/v2/groups/7": {"group": {"is_public": True, "deleted": True}},
            "/api/v2/groups/8": {},
            "/api/v2/groups/5/memberships": _members(3),
            "/api/v2/groups/6/memberships": _members(2),
            "/api/v2/help_center/user_segments/1": {
                "user_segment": {"user_type": "staff", "group_ids": [6]}
            },
            "/api/v2/help_center/user_segments/2": {
                "user_segment": {"user_type": "signed_in_users"}
            },
            "/api/v2/help_center/user_segments/3": {},
            "/api/v2/help_center/user_segments/4": 403,
        }

    def adapter(self) -> ZendeskConnectorAdapter:
        def handle(request: httpx.Request) -> httpx.Response:
            answer = self.answers.get(request.url.path, 404)
            if isinstance(answer, int):
                return httpx.Response(answer, json={})
            return httpx.Response(200, json=answer)

        return ZendeskConnectorAdapter(transport=httpx.MockTransport(handle))

    async def members(self, *group_ids: str) -> dict[str, list[str]]:
        found = await self.adapter().fetch_group_members(
            group_ids=list(group_ids), decrypted_credential=credential()
        )
        return {g.group_id: sorted(m.provider_id for m in g.members) for g in found}


def _members(*user_ids: int) -> dict[str, Any]:
    return {
        "group_memberships": [{"user_id": value} for value in user_ids],
        "meta": {"has_more": False},
    }


async def test_group_members() -> None:
    desk = Desk()
    found = await desk.members(
        "ticket-group:5",
        "ticket-group:6",
        "ticket-group:7",
        "ticket-group:8",
        "ticket-group:9",
        "ticket-group:none",
        "segment:1",
        "segment:2",
        "segment:3",
        "segment:4",
        "other",
    )
    assert found == {
        "ticket-group:5": ["1", "2", "3", "4"],
        "ticket-group:6": ["1", "2"],  # private: members and admins
        "ticket-group:7": [],
        "ticket-group:8": [],
        "ticket-group:9": [],
        "ticket-group:none": ["1", "2", "4"],
        "segment:1": ["2"],
        "segment:2": ["1", "2", "3", "4"],
        "segment:3": [],
    }

    desk.answers["/api/v2/groups/5/memberships"] = _members()
    assert (await desk.members("ticket-group:5"))["ticket-group:5"] == ["1", "2", "4"]
    # Two segments of the same group read its memberships once.
    desk.answers["/api/v2/help_center/user_segments/5"] = desk.answers[
        "/api/v2/help_center/user_segments/1"
    ]
    assert await desk.members("segment:1", "segment:5") == {"segment:1": ["2"], "segment:5": ["2"]}


async def test_unreadable_roles_and_people() -> None:
    desk = Desk()
    desk.answers["/api/v2/custom_roles"] = 403
    assert await desk.members("ticket-group:none") == {"ticket-group:none": ["1", "2"]}
    desk.answers["/api/v2/users"] = 403
    assert await desk.members("ticket-group:none") == {}
    assert await desk.members() == {}


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ConnectorContentError),
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorContentError),
        (422, ConnectorContentError),
        (429, ConnectorRateLimitError),
        (302, ConnectorProviderUnavailableError),
        (503, ConnectorProviderUnavailableError),
    ],
)
async def test_status_errors(status: int, error: type[Exception]) -> None:
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        headers = {"Retry-After": "7", "Location": "https://evil.example.net/"}
        return httpx.Response(status, headers=headers, json={"error": "text"})

    async with zendesk_client(credential(), httpx.MockTransport(handle)) as client:
        with pytest.raises(error) as raised:
            await client.get("/api/v2/users/me")
    assert calls == ["acme.zendesk.com"]
    if isinstance(raised.value, ConnectorRateLimitError):
        assert raised.value.retry_after_seconds == 7


@pytest.mark.parametrize("body", [b"not json", b"[1]"])
async def test_unreadable_answers(body: bytes) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    async with zendesk_client(credential(), transport) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.get("/x")


async def test_connection_errors_and_size(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    async with zendesk_client(credential(), httpx.MockTransport(fail)) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.get("/x")
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 5)
    big = httpx.MockTransport(lambda request: httpx.Response(200, json={"a": "long text"}))
    async with zendesk_client(credential(), big) as client:
        with pytest.raises(ConnectorContentError, match="too large"):
            await client.get("/x")


async def test_paging_never_ends_silently(monkeypatch: pytest.MonkeyPatch) -> None:
    for data in (
        {},
        {"meta": {}},
        {"meta": {"has_more": True}},
        {"meta": {"has_more": True, "after_cursor": "same"}},
    ):
        with pytest.raises(ConnectorProviderUnavailableError):
            next_after(data, "same")
    with pytest.raises(ConnectorProviderUnavailableError):
        records({}, "users")

    monkeypatch.setattr(client_module, "MAX_LIST_PAGES", 2)
    counter = iter(range(10))
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"meta": {"has_more": True, "after_cursor": str(next(counter))}}
        )
    )
    async with zendesk_client(credential(), transport) as client:
        with pytest.raises(ConnectorProviderUnavailableError, match="too many"):
            async for _ in client.pages("/x"):
                pass


@pytest.mark.parametrize(
    "broken",
    [
        {"access_token": ""},
        {"subdomain": "evil.com/"},
        {"subdomain": "a.zendesk.com@evil"},
        {"subdomain": None},
    ],
)
async def test_bad_credential(broken: dict[str, Any]) -> None:
    with pytest.raises((ConnectorAuthError, ConnectorPermissionError)):
        async with zendesk_client(credential(**broken)):
            pass


@pytest.mark.parametrize(
    "broken",
    [
        {"history_months": 500},
        {"history_months": "12"},
        {"ticket_group_ids": ["1 status:open"]},
        {"brand_ids": "1"},
    ],
)
def test_bad_settings_fail_instead_of_widening(broken: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(credential(**broken))


async def test_long_conversations_are_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.connectors.providers.zendesk import normalizer, tickets

    monkeypatch.setattr(tickets, "MAX_COMMENT_PAGES", 2)
    counter = iter(range(10))

    def handle(request: httpx.Request) -> httpx.Response:
        number = next(counter)
        meta = {"has_more": True, "after_cursor": str(number)}
        return httpx.Response(200, json={"comments": [{"id": number}], "meta": meta})

    async with zendesk_client(credential(), httpx.MockTransport(handle)) as client:
        assert len(await tickets._comments(client, 1)) == 2

    monkeypatch.setattr(normalizer, "MAX_TEXT_CHARS", 10)
    text = ticket_text({"id": 1, "subject": "A long subject"}, [], {}, parse_settings({}), {})
    assert text == "A long sub\n[truncated]\n"


def test_text_helpers() -> None:
    html = "<h1>T</h1><script>x()</script><style>p{}</style><table><tr><td>a</td><td>b</td></tr>"
    assert html_to_text(html + "</table><ul><li>one</li><li>two</li></ul>") == (
        "T\n\na b\n\none\n\ntwo"
    )
    assert timestamp(None).year == 1970
    assert timestamp("2026-01-01T00:00:00").tzinfo is not None
    assert ticket_title({"id": 4}) == "Ticket 4"
    settings = parse_settings({"custom_field_ids": ["1", "2"], "ticket_fields": []})
    text = ticket_text(
        {"id": 4, "custom_fields": [{"id": 1, "value": True}, {"id": 2, "value": False}]},
        [{"public": True, "html_body": "<p>hi</p>", "author_id": 9}],
        {},
        settings,
        {"1": "Yes", "2": "No"},
    )
    assert "Yes: yes\nNo: no" in text and "Unknown author (1970-01-01 00:00 UTC):\nhi" in text


def test_article_url_falls_back_to_the_account_host() -> None:
    scope = Scope(uuid4(), uuid4())
    settings = parse_settings(credential())
    item = article_item(
        scope, settings, article(1, html_url="javascript:x", title=" "), ItemAccess.unknown()
    )
    assert item.source_url == "https://acme.zendesk.com/hc/articles/1"
    assert item.title == "Article 1"
    assert item.visibility == "restricted"


async def test_custom_roles_are_read_only_when_used() -> None:
    desk = Desk()
    desk.answers["/api/v2/users"]["users"] = [_staff(2)]
    del desk.answers["/api/v2/custom_roles"]
    assert await desk.members("ticket-group:none") == {"ticket-group:none": ["2"]}
