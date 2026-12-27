"""Microsoft Teams connector: settings, Graph errors, text, access, sources, registration."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.microsoft_teams import client as client_module
from app.domains.connectors.providers.microsoft_teams import config, normalizer
from app.domains.connectors.providers.microsoft_teams.access import thread_access
from app.domains.connectors.providers.microsoft_teams.adapter import MicrosoftTeamsAdapter
from app.domains.connectors.providers.microsoft_teams.client import GraphClient, checked_link
from app.domains.connectors.providers.microsoft_teams.config import ChannelRef
from app.domains.connectors.providers.microsoft_teams.normalizer import Thread
from app.domains.connectors.providers.microsoft_teams.threads import list_threads
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.test_connector_microsoft_teams import BASE, GENERAL, NOW, TEAM, message

CHANNEL = ChannelRef(TEAM, "19:general@thread.tacv2")
MESSAGES = f"{BASE}/teams/{TEAM}/channels/19:general@thread.tacv2/messages"
CREDENTIAL = {"access_token": "placeholder"}
OTHER_TEAM = "22222222-2222-4222-8222-222222222222"
THIRD_TEAM = "33333333-3333-4333-8333-333333333333"
TENANT = "99999999-9999-4999-8999-999999999999"


def graph_client(*answers: httpx.Response | Exception, seen: list[Any] | None = None) -> Any:
    queue = list(answers)

    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return GraphClient(httpx.MockTransport(handle))


# -- settings -------------------------------------------------------------------------------


def test_channel_settings() -> None:
    upper = GENERAL.replace(TEAM, TEAM.upper())
    chosen = config.chosen_channels({"channel_ids": f"{upper}, {GENERAL}\n"}, None)
    assert [channel.key for channel in chosen] == [GENERAL]
    assert config.chosen_channels({}, GENERAL) == [CHANNEL]
    pair = [GENERAL.replace("general", "z"), GENERAL]
    assert config.chosen_channels({"channel_ids": pair}, None) == config.chosen_channels(
        {"channel_ids": pair[::-1]}, None
    )
    for bad in (None, [], "", {"a": 1}, [TEAM], [f"{TEAM}/19:x@thread.v2"], ["../x"], [None]):
        with pytest.raises(ConnectorContentError):
            config.chosen_channels({"channel_ids": bad}, None)
    many = [f"{TEAM}/19:c{number}@thread.tacv2" for number in range(101)]
    with pytest.raises(ConnectorContentError, match="At most"):
        config.chosen_channels({"channel_ids": many}, None)


def test_history_setting() -> None:
    assert NOW - config.history_cutoff({}, NOW) == timedelta(days=372)
    assert NOW - config.history_cutoff({"history_months": "2"}, NOW) == timedelta(days=62)
    for bad in (0, 121, "many"):
        with pytest.raises(ConnectorContentError):
            config.history_cutoff({"history_months": bad}, NOW)


def test_registration_and_plugin() -> None:
    registration = default_provider_registry.require("microsoft-teams")
    assert registration.oauth is not None
    assert not any("Write" in scope for scope in registration.oauth.allowed_scopes)
    assert registration.source_field == "channel_ids"
    assert registration.reports_access
    adapter = default_sync_adapter_registry.require("microsoft-teams")
    assert isinstance(adapter, MicrosoftTeamsAdapter)
    assert adapter._now().tzinfo is UTC


# -- Graph calls ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403, json=[]), ConnectorPermissionError),
        (httpx.Response(404, content=b"no json"), ConnectorPermissionError),
        (httpx.Response(400), ConnectorContentError),
        (httpx.Response(410), ConnectorContentError),
        (httpx.Response(418), ConnectorContentError),
        (httpx.Response(302, headers={"Location": "https://evil.test/"}), ConnectorContentError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.ConnectError("down"), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[1]), ConnectorProviderUnavailableError),
    ],
)
async def test_error_table(answer: httpx.Response | Exception, error: type[Exception]) -> None:
    seen: list[httpx.Request] = []
    async with graph_client(answer, seen=seen).session(CREDENTIAL) as graph:
        with pytest.raises(error) as caught:
            await graph.message(CHANNEL, "1")
    assert len(seen) == 1  # A redirect is not followed.
    assert "placeholder" not in str(caught.value)
    assert TEAM not in str(caught.value)


async def test_rate_limit_keeps_the_wait_time() -> None:
    answer = httpx.Response(429, headers={"Retry-After": "17"})
    async with graph_client(answer).session(CREDENTIAL) as graph:
        with pytest.raises(ConnectorRateLimitError) as caught:
            await graph.message(CHANNEL, "1")
    assert caught.value.retry_after_seconds == 17


async def test_missing_token_and_large_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConnectorAuthError):
        async with graph_client().session({"access_token": " "}):
            pass
    monkeypatch.setattr(client_module, "_MAX_RESPONSE_BYTES", 5)
    async with graph_client(httpx.Response(200, json={"a": "long"})).session(CREDENTIAL) as graph:
        with pytest.raises(ConnectorContentError, match="too large"):
            await graph.message(CHANNEL, "1")


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.test/v1.0/teams",
        "http://graph.microsoft.com/v1.0/teams",
        "https://user@graph.microsoft.com/v1.0/teams",
        "https://graph.microsoft.com:444/v1.0/teams",
        "https://graph.microsoft.com.evil.test/v1.0/teams",
        "https://graph.microsoft.com/beta/teams",
        "https://graph.microsoft.com/v1.0/teams/../users",
        f"https://graph.microsoft.com/v1.0/teams/{OTHER_TEAM}/channels",
        "https://[broken/v1.0/teams",
        None,
    ],
)
async def test_hostile_next_link_is_refused(link: object) -> None:
    with pytest.raises(ConnectorContentError, match="outside"):
        checked_link(link, within=(TEAM,))


async def test_paging_never_loops_or_cuts(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(*answers: dict[str, Any]) -> Any:
        responses = [httpx.Response(200, json=answer) for answer in answers]
        async with graph_client(*responses).session(CREDENTIAL) as graph:
            return await graph.all_rows(MESSAGES, within=(TEAM,))

    second = {"value": [{"id": "2"}], "@odata.nextLink": f"{MESSAGES}?p=3"}
    first = {"value": [{"id": "1"}], "@odata.nextLink": f"{MESSAGES}?p=2"}
    assert len(await read(first, second, {"value": []})) == 2
    with pytest.raises(ConnectorContentError, match="same page"):
        await read(first, first)
    for bad in ({}, {"value": None}, {"value": [1]}):
        with pytest.raises(ConnectorContentError, match="usable"):
            await read(bad)
    monkeypatch.setattr(client_module, "_MAX_NESTED_PAGES", 2)
    assert len(await read(first, {"value": []})) == 1
    with pytest.raises(ConnectorContentError, match="too many"):
        await read(first, second)


async def test_replies_are_complete() -> None:
    more = f"{MESSAGES}/1/replies?$skiptoken=x"
    listed = {**message(1, "one", NOW), "replies": [message(3, "c", NOW)]}
    listed["replies@odata.nextLink"] = more
    silent = message(2, "two", NOW)  # No ``replies`` at all: asked for, not assumed empty.
    pages = (
        {"value": [listed, silent]},
        {"value": [message(4, "d", NOW), message(3, "c", NOW)]},
        {"value": [message(5, "e", NOW)]},
    )
    responses = [httpx.Response(200, json=page) for page in pages]
    async with graph_client(*responses).session(CREDENTIAL) as graph:
        page = await list_threads(graph, CHANNEL, url=None, cutoff=NOW, page_size=500)
    assert [[reply["id"] for reply in thread.replies] for thread in page.threads] == [
        ["3", "4"],
        ["5"],
    ]


# -- text -----------------------------------------------------------------------------------


def test_html_to_text() -> None:
    html = (
        '<div>Hello&nbsp;<at id="0">Jane</at> <emoji alt=":)"></emoji></div>'
        '<p>See <a href="https://example.test/a">the  page</a>, '
        '<a href="https://example.test/b">https://example.test/b</a> '
        '<a href="javascript:x">click</a></a></p><ul><li>one</li></ul>'
        "<codeblock><code>a\n  b</code></codeblock></codeblock>"
        "<table><tr><td>x</td><td>y</td></tr></table>"
        '<style>p{}</style></style><attachment id="1">hidden</attachment><emoji></emoji>'
    )
    assert normalizer.html_to_text(html).split("\n") == [
        "Hello Jane :)",
        "See the page (https://example.test/a), https://example.test/b click",
        "- one",
        "a",
        "  b",
        " x y",
    ]


def test_message_text_and_files() -> None:
    files = [
        {"contentType": "reference", "name": "Plan  A", "contentUrl": "https://sp.test/a.docx"},
        {"contentType": "reference", "contentUrl": "https://sp.test/b"},
        {"contentType": "reference", "contentUrl": "file:///x"},
        {"contentType": "application/vnd.microsoft.card.adaptive", "content": "{}"},
        "junk",
    ]
    row = message(1, "body", NOW, subject=" Big  news ", attachments=files)
    assert normalizer.message_text(row).split("\n") == [
        "Big news",
        "body",
        "File: Plan A (https://sp.test/a.docx)",
        "File: file (https://sp.test/b)",
    ]
    html = message(1, "", NOW, body={"contentType": "html", "content": "<p>a</p>"})
    assert normalizer.message_text(html) == "a"


@pytest.mark.parametrize(
    "hidden",
    [
        {"messageType": "systemEventMessage"},
        {"messageType": "unknownFutureValue"},
        {"deletedDateTime": "2026-06-01T12:00:00Z"},
        {"policyViolation": {"dlpAction": "notifySender,blockAccess"}},
        {"body": None},
    ],
)
def test_hidden_messages_give_no_text(hidden: dict[str, Any]) -> None:
    row = message(1, "secret", NOW, **hidden)
    assert normalizer.message_text(row) == ""
    assert normalizer.render_thread(Thread(CHANNEL, row, ())) is None
    # Its replies are still shown in Teams, so they stay findable.
    rendered = normalizer.render_thread(Thread(CHANNEL, row, (message(2, "visible", NOW),)))
    assert rendered is not None
    assert rendered[0] == "visible"
    assert "secret" not in rendered[1]


def test_rendering_is_stable_and_unique_per_thread() -> None:
    root = message(1, "x" * 200, NOW, policyViolation={"dlpAction": "notifySender"})
    bot = message(2, "beep", NOW, **{"from": {"user": None, "application": {"displayName": "Bot"}}})
    nobody = message(3, "who", NOW, **{"from": None})
    one = normalizer.render_thread(Thread(CHANNEL, root, (nobody, bot)))
    two = normalizer.render_thread(Thread(CHANNEL, {**root, "reactions": [1]}, (bot, nobody)))
    assert one == two and one is not None
    assert one[0] == "x" * 117 + "..."
    assert "Bot (2026" in one[1] and "Unknown (2026" in one[1]
    elsewhere = ChannelRef(OTHER_TEAM, CHANNEL.channel_id)
    assert normalizer.render_thread(Thread(elsewhere, root, (nobody, bot))) != one


def test_item_link_and_access() -> None:
    context = normalizer.ItemContext(uuid4(), uuid4(), uuid4())
    good = "https://teams.microsoft.com/l/message/x/1?groupId=g"
    for given, expected in ((good, good), ("https://evil.test/", None), (None, None)):
        thread = Thread(CHANNEL, message(1, "t", NOW, webUrl=given), ())
        rendered = normalizer.render_thread(thread)
        assert rendered is not None
        item = normalizer.build_item(thread, rendered, context=context, channel_name="Gen")
        assert item.source_url.startswith("https://teams.microsoft.com/l/message/")
        assert expected is None or item.source_url == expected
        assert item.visibility == "restricted"
        assert item.access == thread_access(TEAM)
        assert item.access is not None and item.access.mode is ItemAccessMode.restricted
        assert item.external_source_id == context.external_source_id
    assert normalizer.thread_title("\nrest") == "Channel thread"


def test_broken_messages_are_errors() -> None:
    with pytest.raises(ConnectorContentError, match="id"):
        normalizer.message_id({"id": "../1"})
    with pytest.raises(ConnectorContentError, match="time"):
        normalizer.parse_time(None)
    assert normalizer.parse_time("2026-06-01T12:00:00") == datetime(2026, 6, 1, 12, tzinfo=UTC)
    assert normalizer.root_id({"id": "2", "replyToId": "1"}) == "1"


# -- access ---------------------------------------------------------------------------------

ORGANIZATION = {"id": TENANT.upper(), "verifiedDomains": [{"name": "Contoso.test"}, "junk"]}


def member(user_id: str, email: str | None, **extra: Any) -> dict[str, Any]:
    return {"userId": user_id, "email": email, "roles": [], "tenantId": TENANT, **extra}


def access_adapter(routes: dict[str, httpx.Response]) -> MicrosoftTeamsAdapter:
    def handle(request: httpx.Request) -> httpx.Response:
        return next(answer for part, answer in routes.items() if part in request.url.path)

    return MicrosoftTeamsAdapter(transport=httpx.MockTransport(handle))


async def test_team_members_and_untrusted_addresses() -> None:
    people = [
        member("owner", "Olga@contoso.test", roles=["owner"]),
        member("guest", "guest@contoso.test", roles=["guest"]),
        member("no-roles", "a@contoso.test", roles=None),
        member("other-domain", "ceo@fabrikam.test"),
        member("other-tenant", "b@contoso.test", tenantId=OTHER_TEAM),
        member("no-tenant", "c@contoso.test", tenantId=None),
        member("no-mail", None),
        member("half-mail", "@contoso.test"),
        member("", "nobody@contoso.test"),
    ]
    adapter = access_adapter(
        {
            "organization": httpx.Response(200, json={"value": [ORGANIZATION]}),
            TEAM: httpx.Response(200, json={"value": people}),
            OTHER_TEAM: httpx.Response(404),
            THIRD_TEAM: httpx.Response(403),
        }
    )
    groups = await adapter.fetch_group_members(
        group_ids=[TEAM, OTHER_TEAM, THIRD_TEAM, "../me"], decrypted_credential=CREDENTIAL
    )
    # Gone: nobody. Unreadable: left out. Not a team id: never asked for.
    assert [group.group_id for group in groups] == [TEAM, OTHER_TEAM]
    assert groups[1].members == ()
    emails = {person.provider_id: person.email for person in groups[0].members}
    assert len(emails) == 8
    assert {key for key, email in emails.items() if email} == {"owner"}
    assert emails["owner"] == "olga@contoso.test"


@pytest.mark.parametrize(
    "answer", [httpx.Response(403), httpx.Response(503), httpx.Response(200, json={"value": []})]
)
async def test_no_groups_without_the_proven_domains(answer: httpx.Response) -> None:
    adapter = access_adapter({"organization": answer})
    assert (
        await adapter.fetch_group_members(group_ids=[TEAM], decrypted_credential=CREDENTIAL) == []
    )


async def test_members_when_every_team_can_be_read() -> None:
    adapter = access_adapter(
        {
            "organization": httpx.Response(200, json={"value": [ORGANIZATION]}),
            TEAM: httpx.Response(200, json={"value": [member("ann", "ann@contoso.test")]}),
        }
    )
    groups = await adapter.fetch_group_members(group_ids=[TEAM], decrypted_credential=CREDENTIAL)
    assert [person.email for person in groups[0].members] == ["ann@contoso.test"]


async def test_revoked_sign_in_is_reported_while_reading_members() -> None:
    adapter = access_adapter(
        {
            "organization": httpx.Response(200, json={"value": [ORGANIZATION]}),
            TEAM: httpx.Response(401),
        }
    )
    with pytest.raises(ConnectorAuthError):
        await adapter.fetch_group_members(group_ids=[TEAM], decrypted_credential=CREDENTIAL)


# -- sources --------------------------------------------------------------------------------


async def test_discovery() -> None:
    def channel(name: str, kind: str, suffix: str = "tacv2") -> dict[str, Any]:
        return {
            "id": f"19:{name}@thread.{suffix}",
            "displayName": name if name != "nameless" else None,
            "membershipType": kind,
        }

    teams = [
        {"id": THIRD_TEAM, "displayName": "Gone"},
        {"id": OTHER_TEAM, "displayName": None},
        {"id": TEAM, "displayName": "Sales", "isArchived": True},
        {"id": "junk"},
    ]
    sales = [
        channel("General", "standard"),
        channel("Board", "private"),
        channel("Partners", "shared"),
        channel("chat", "standard", "v2"),
    ]
    adapter = access_adapter(
        {
            "joinedTeams": httpx.Response(200, json={"value": teams}),
            TEAM: httpx.Response(200, json={"value": sales}),
            OTHER_TEAM: httpx.Response(200, json={"value": [channel("nameless", "standard")]}),
            THIRD_TEAM: httpx.Response(404),
        }
    )

    async def find(**kwargs: Any) -> Any:
        return await adapter.discover_sources(decrypted_credential=CREDENTIAL, **kwargs)

    first = await find(page_size=1)
    assert [source.provider_source_id for source in first.sources] == [
        TEAM,
        GENERAL.replace("general", "General"),
    ]
    assert first.sources[1].parent_provider_source_id == TEAM
    assert first.sources[0].metadata == {"selectable": False, "archived": True}
    second = await find(page_size=1, cursor=first.next_cursor)
    assert [source.name for source in second.sources] == [
        "Unnamed team",
        "Unnamed channel",
    ]
    last = await find(cursor=second.next_cursor)
    assert (last.sources, last.next_cursor) == ([], None)
    assert len((await find(query="gener")).sources) == 2
    assert len((await find(query="SALES")).sources) == 2
    assert (await find(query="partners")).sources == []
