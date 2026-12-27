"""Slack connector: errors, waiting, hostile addresses, readers, discovery, and sign-in."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.domains.connectors.providers.slack import plugin
from app.domains.connectors.providers.slack.client import Patience, SlackClient
from app.domains.connectors.providers.slack.config import SlackConfig
from app.domains.connectors.providers.slack.directory import Directory, read_person
from app.domains.connectors.providers.slack.memory import Memory
from app.domains.connectors.providers.slack.normalizer import (
    Channel,
    Origin,
    file_name,
    plain_text,
    readable_file,
    thread_document,
)
from app.domains.connectors.providers.slack.registration import REGISTRATION
from app.domains.connectors.providers.slack.timeline import history_start, ts_time
from app.domains.connectors.schemas.credentials import OAuthTokenResponse
from app.domains.connectors.services import oauth_lifecycle
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.test_connector_slack_fake import (
    NOW,
    TOKEN,
    FakeSlack,
    at,
    credential,
    full,
    make_adapter,
    message,
    shared_file,
    user,
    workspace,
)


def client(slack: FakeSlack, **kwargs: Any) -> SlackClient:
    return SlackClient(TOKEN, transport=slack.transport(), **kwargs)


ERRORS: list[tuple[Any, type[Exception], str]] = [
    ({"ok": False, "error": "token_revoked"}, ConnectorAuthError, "token_revoked"),
    ({"ok": False, "error": "not_in_channel"}, ConnectorPermissionError, "not_in_channel"),
    ({"ok": False, "error": "Secret <text>"}, ConnectorPermissionError, "unknown_error"),
    ({"ok": False}, ConnectorPermissionError, "unknown_error"),
    ({"ok": False, "error": "ratelimited"}, ConnectorRateLimitError, "limits"),
    ({"ok": False, "error": "internal_error"}, ConnectorProviderUnavailableError, "internal"),
    ({"ok": False, "error": "thread_not_found"}, ConnectorContentError, "thread_not_found"),
    (httpx.Response(401), ConnectorAuthError, "401"),
    (httpx.Response(403), ConnectorPermissionError, "http_403"),
    (httpx.Response(429), ConnectorRateLimitError, "limits"),
    (httpx.Response(503), ConnectorProviderUnavailableError, "503"),
    (httpx.Response(302, headers={"location": "https://evil.test"}), Exception, "302"),
    (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError, "not JSON"),
    (httpx.Response(200, json=[]), ConnectorProviderUnavailableError, "not an object"),
    (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError, "ReadTimeout"),
]


@pytest.mark.parametrize(("answer", "error", "text"), ERRORS)
async def test_slack_errors_are_mapped(answer: Any, error: type[Exception], text: str) -> None:
    slack = FakeSlack(script={"auth.test": [answer]})
    with pytest.raises(error, match=text) as caught:
        await client(slack).call("auth.test")
    assert TOKEN not in str(caught.value)
    assert "Secret" not in str(caught.value)
    assert len(slack.requests) == 1


async def test_retry_after_is_passed_on_or_waited_for() -> None:
    limited = httpx.Response(429, headers={"Retry-After": "20"})
    slack = FakeSlack(script={"auth.test": [limited, limited]})
    sleep = AsyncMock()
    await client(slack, patience=Patience(sleep=sleep)).call("auth.test")
    assert [call.args for call in sleep.await_args_list] == [(20,), (20,)]
    slack.script["auth.test"] = [limited]
    with pytest.raises(ConnectorRateLimitError) as caught:
        await client(slack, patience=Patience(seconds_left=10, sleep=sleep)).call("auth.test")
    assert caught.value.retry_after_seconds == 20


async def test_page_size_falls_back_to_the_limit_of_unlisted_apps() -> None:
    refused = {"ok": False, "error": "invalid_limit"}
    slack = workspace()
    slack.script["conversations.history"] = [refused]
    items, _ = await full(make_adapter(slack))
    assert len(items) == 3
    limits = [p["limit"] for name, p in slack.calls if name == "conversations.history"]
    assert limits[:2] == ["100", "15"]
    for error, limit in (("invalid_limit", 15), ("not_in_channel", 100)):
        slack.script["conversations.history"] = [{"ok": False, "error": error}]
        with pytest.raises(ConnectorPermissionError):
            await client(slack).messages("conversations.history", limit, channel="C01")


async def test_repeating_cursor_stops_a_list() -> None:
    page = {"ok": True, "members": ["U1"], "response_metadata": {"next_cursor": "same"}}
    slack = FakeSlack(script={"conversations.members": [page] * 3})
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
        await client(slack).listing("conversations.members", "members", 5, channel="C01")
    slack = FakeSlack(script={"users.list": [page] * 3})
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
        await Directory("T1").load(client(slack))


async def test_directory_continues_after_a_rate_limit() -> None:
    slack = FakeSlack(page_cap=1, script={"users.list": [None, httpx.Response(429)]})
    directory = Directory("T1")
    with pytest.raises(ConnectorRateLimitError):
        await directory.load(client(slack))
    await directory.load(client(slack))
    assert set(directory.people) == {"U1", "U2"}
    assert slack.count("users.list") == 3


# -- files ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        None,
        "http://files.slack.com/x",
        "https://files.slack.com.evil.test/x",
        "https://evil.test/files.slack.com",
        "https://files.slack.com:8443/x",
        "https://files.slack.com:port/x",
        "https://user@files.slack.com/x",
    ],
)
async def test_token_only_goes_to_the_slack_file_host(url: str | None) -> None:
    slack = FakeSlack()
    with pytest.raises(ConnectorContentError, match="not hosted by Slack"):
        await client(slack).download(url, max_bytes=100)
    assert slack.requests == []


async def test_download_stops_at_redirects_size_and_errors() -> None:
    url = "https://files.slack.com/files-pri/T1-F01/plan.pdf"
    slack = FakeSlack(
        script={
            "download": [
                httpx.Response(302, headers={"location": "https://evil.test/"}),
                httpx.Response(403),
                httpx.ConnectError("down"),
            ]
        }
    )
    with pytest.raises(ConnectorContentError, match="redirected"):
        await client(slack).download(url, max_bytes=100)
    with pytest.raises(ConnectorPermissionError, match="http_403"):
        await client(slack).download(url, max_bytes=100)
    with pytest.raises(ConnectorProviderUnavailableError, match="ConnectError"):
        await client(slack).download(url, max_bytes=100)
    with pytest.raises(ConnectorProviderUnavailableError, match="InvalidURL"):
        await client(slack).download(url + "\x01", max_bytes=100)
    with pytest.raises(ConnectorContentError, match="larger"):
        await client(slack).download(url, max_bytes=3)
    assert {request.url.host for request in slack.requests} == {"files.slack.com"}


async def _load(slack: FakeSlack, item_id: str = "file:C01:F01", **changes: Any) -> Any:
    return await make_adapter(slack).download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=credential(**changes)
    )


async def test_file_must_still_be_shared_and_readable() -> None:
    slack = workspace()
    slack.files["F01"] = shared_file(channels=["C09"])
    with pytest.raises(ConnectorPermissionError, match="no longer shared"):
        await _load(slack)
    slack.files["F01"] = shared_file(channels=[], groups=["C01"])
    with pytest.raises(ConnectorPermissionError, match="no longer shared"):
        await _load(slack)  # Private channels are off.
    assert await _load(slack, include_private_channels=True)
    slack.files["F01"] = shared_file(mode="external", is_external=True)
    with pytest.raises(ConnectorContentError, match="format"):
        await _load(slack)
    slack.files["F01"] = shared_file()
    slack.script["download"] = [
        httpx.Response(200, text="Sign in", headers={"content-type": "text/html; charset=utf-8"})
    ]
    with pytest.raises(ConnectorPermissionError, match="did not allow"):
        await _load(slack)


async def test_documents_that_cannot_be_read_again() -> None:
    slack = workspace()
    assert await _load(slack, "message:1") is None
    with pytest.raises(ConnectorContentError, match="no longer exist"):
        await _load(slack, "day:C01:2026-06-01")
    slack.channels.clear()
    with pytest.raises(ConnectorPermissionError, match="no longer be read"):
        await _load(slack, "day:C01:2026-06-01")


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "../x"},
        {"mode": "tombstone"},
        {"is_external": True},
        {"file_access": "check_file_info"},
        {"mimetype": "video/mp4"},
        {"size": 101},
        {"size": None},
    ],
)
def test_files_that_are_left_out(changes: dict[str, Any]) -> None:
    assert readable_file(shared_file(), 100)
    assert not readable_file(shared_file(**changes), 100)


# -- access ---------------------------------------------------------------------------


async def _readers(slack: FakeSlack, ids: list[str], **changes: Any) -> dict[str, Any]:
    groups = await make_adapter(slack).fetch_group_members(
        group_ids=ids, decrypted_credential=credential(**changes)
    )
    return {g.group_id: {m.provider_id: m.email for m in g.members} for g in groups}


def _people() -> list[dict[str, Any]]:
    return [
        user("U1", "Ann"),
        user("U2", "Bob", is_email_confirmed=False),
        user("U3", "Guest", is_restricted=True),
        user("U4", "Outsider", team_id="T9"),
        user("U5", "Gone", deleted=True),
        user("U6", "Robot", is_bot=True),
        user("U7", "Stranger", is_stranger=True),
        user("U8", "Invited", is_invited_user=True),
        user("U9", "Grid", team_id="E1", enterprise_user={"teams": ["T1", "T2"]}),
        user("USLACKBOT", "Slackbot"),
        {"id": "U10", "team_id": "T1", "name": "bare"},
    ]


async def test_public_channel_is_for_full_members_and_its_guests() -> None:
    slack = workspace()
    slack.users = _people()
    everyone = {"U1": "ann@example.test", "U2": None, "U9": "grid@example.test"}
    assert await _readers(slack, ["C01"]) == {"C01": everyone}
    slack.members["C01"] = ["U1", "U3", "U4", "U5", "U7"]
    slack.channels["C01"]["is_ext_shared"] = True
    readers = await _readers(slack, ["C01", "C01"])
    assert readers == {"C01": {**everyone, "U3": "guest@example.test"}}


async def test_private_channel_is_for_its_members_only() -> None:
    slack = workspace()
    slack.users = _people()
    slack.channels["C01"]["is_private"] = True
    slack.members["C01"] = ["U1", "U3", "U4"]
    private = {"include_private_channels": True}
    expected = {"U1": "ann@example.test", "U3": "guest@example.test"}
    assert await _readers(slack, ["C01"], **private) == {"C01": expected}
    slack.members["C01"] = ["U3"]  # Ann left.
    assert set((await _readers(slack, ["C01"], **private))["C01"]) == {"U3"}
    del slack.channels["C01"]["is_private"]  # Unclear counts as private.
    assert set((await _readers(slack, ["C01"], **private))["C01"]) == {"U3"}
    assert await _readers(slack, ["C01"]) == {"C01": {}}  # The option was turned off.


async def test_channels_that_are_gone_have_no_readers_and_unread_ones_are_left_out() -> None:
    slack = workspace()
    slack.channel("C02")
    slack.channel("C03", is_mpim=True)
    down = {"ok": False, "error": "internal_error"}
    slack.script["conversations.info"] = [
        {"ok": False, "error": "missing_scope"},
        down,
        None,
        None,
        {"ok": True, "channel": {"id": "C99"}},
        {"ok": False, "error": "access_denied"},
    ]
    ids = ["not a channel", "C01", "C02", "C03", "C04", "C05", "C06"]
    assert await _readers(slack, ids) == {"C01": {}, "C03": {}, "C04": {}}

    slack.script = {"conversations.members": [down]}
    assert set(await _readers(slack, ["C01", "C02"])) == {"C02"}
    slack.script = {"users.list": [down]}
    assert await _readers(slack, ["C01", "C04"]) == {"C04": {}}
    slack.script = {"conversations.info": [{"ok": False, "error": "invalid_auth"}]}
    with pytest.raises(ConnectorAuthError):
        await _readers(slack, ["C01"])


def test_people_without_an_id_are_skipped() -> None:
    assert read_person({"id": ""}, "T1") is None
    assert read_person("U1", "T1") is None


# -- setup ----------------------------------------------------------------------------


async def test_discovery_lists_channels_that_can_be_chosen() -> None:
    slack = FakeSlack()
    slack.channel("C01", "general")
    slack.channel("C02", "secret", is_private=True)
    slack.channel("C03", "sales", is_member=False, is_ext_shared=True)
    slack.channel("D01", "dm", is_im=True)
    slack.channel("X", "odd")
    adapter = make_adapter(slack)
    page = await adapter.discover_sources(decrypted_credential=credential())
    assert [source.name for source in page.sources] == ["general", "sales"]
    assert page.sources[1].metadata == {
        "app_is_member": False,
        "shared_with_other_organizations": True,
    }
    assert slack.calls[0][1]["types"] == "public_channel"
    page = await adapter.discover_sources(
        decrypted_credential=credential(include_private_channels=True), query="#SEC"
    )
    assert [source.source_type for source in page.sources] == ["private_channel"]
    slack.script["conversations.list"] = [{"ok": True, "channels": ["odd"]}]
    assert (await adapter.discover_sources(decrypted_credential=credential())).sources == []


async def test_discovery_pages_and_rate_limits() -> None:
    slack = FakeSlack(page_cap=1)
    for number in range(1, 9):
        slack.channel(f"C0{number}", f"room-{number}")
    adapter = make_adapter(slack)
    page = await adapter.discover_sources(decrypted_credential=credential(), page_size=2)
    assert [source.name for source in page.sources] == ["room-1", "room-2"]
    page = await adapter.discover_sources(
        decrypted_credential=credential(), cursor=page.next_cursor, page_size=50
    )
    assert (len(page.sources), page.next_cursor) == (5, "7")
    slack.script["conversations.list"] = [None, httpx.Response(429)]
    page = await adapter.discover_sources(decrypted_credential=credential())
    assert (len(page.sources), page.next_cursor) == (1, "1")
    slack.script["conversations.list"] = [httpx.Response(429)]
    with pytest.raises(ConnectorRateLimitError):
        await adapter.discover_sources(decrypted_credential=credential())


async def test_token_must_belong_to_the_connected_workspace() -> None:
    slack = workspace()
    slack.team_id = "T2"
    with pytest.raises(ConnectorAuthError, match="another workspace"):
        await full(make_adapter(slack))
    slack.team_id = None
    with pytest.raises(ConnectorContentError, match="one workspace"):
        await full(make_adapter(slack))
    with pytest.raises(ConnectorAuthError, match="no access token"):
        await full(make_adapter(slack), {"channel_ids": ["C01"]})


@pytest.mark.parametrize("url", ["https://evil.test/", "http://acme.slack.com/", None])
async def test_links_use_only_slack_addresses(url: str | None) -> None:
    slack = workspace()
    slack.script["auth.test"] = [{"ok": True, "team_id": "T1", "url": url}]
    items, _ = await full(make_adapter(slack))
    assert {i.source_url for i in items.values()} == {"https://app.slack.com/client/T1/C01"}


async def test_unclear_channel_answer_is_an_error() -> None:
    slack = workspace()
    slack.script["conversations.info"] = [{"ok": True}]
    with pytest.raises(ConnectorProviderUnavailableError, match="no channel"):
        await full(make_adapter(slack))


def test_registration_and_sign_in_values() -> None:
    assert default_provider_registry.require("slack") is REGISTRATION
    assert default_sync_adapter_registry.require("slack") is plugin.ADAPTER
    oauth = REGISTRATION.oauth
    assert oauth is not None
    scopes = list(oauth.default_scopes)
    url = oauth_lifecycle._authorization_url(
        authorization_endpoint=oauth.authorization_endpoint,
        state="s",
        redirect_uri="https://rudix.example/callback",
        scopes=scopes,
        client_id="placeholder",
        additional_params=oauth.additional_authorization_params,
    )
    assert parse_qs(urlsplit(url).query)["scope"] == [
        "channels:read,channels:history,users:read,users:read.email,files:read"
    ]
    # Slack's comma list is not split by the shared code, which then keeps what was asked for.
    answer = OAuthTokenResponse(access_token="placeholder", scope=",".join(reversed(scopes)))
    assert (
        oauth_lifecycle._resolve_effective_oauth_scopes(
            default_provider_registry,
            "slack",
            answer.resolved_scopes(scopes),
            fallback_scopes=scopes,
        )
        == scopes
    )


def test_settings_have_safe_defaults() -> None:
    config = SlackConfig.read({"access_token": "x", "history_months": True, "channel_ids": "C01"})
    assert (config.history_months, config.channel_ids) == (12, ())
    assert (config.include_private, config.include_files) == (False, True)
    assert SlackConfig.read({"access_token": "x", "history_months": 900}).history_months == 60


# -- text -----------------------------------------------------------------------------


def test_markup_becomes_readable_text() -> None:
    directory = Directory("T1")
    person = read_person(user("U1", "Ann"), "T1")
    assert person is not None
    directory.people["U1"] = person
    text = (
        "<@U1> <@U9> <#C1|ops> <#C2> <!here> <!subteam^S1|@team> <!date^1^x|today> "
        "<https://a.test> <https://a.test|https://a.test> <mailto:a@b.test|a@b.test> &lt;b&gt;"
    )
    assert plain_text(text, directory) == (
        "@Ann @Slack user U9 #ops #C2 @here @team today https://a.test https://a.test a@b.test <b>"
    )
    assert plain_text(None, directory) == ""


def test_long_openings_are_cut_and_empty_threads_give_nothing() -> None:
    channel, directory = Channel("C01", "general", False), Directory("T1")
    document = thread_document(channel, at(1), [message(at(1), "word " * 60)], directory)
    assert document is not None
    assert document.title.endswith("wo...")
    assert len(document.title) < 100
    assert thread_document(channel, at(1), [message(at(1), "  ")], directory) is None
    assert file_name({"id": "F1", "name": " ", "title": None}) == "F1"
    assert Origin("o", "c", None, "T1", None).link("C1", at(1)).endswith("/T1/C1")


def test_history_starts_at_a_full_day() -> None:
    assert ts_time(history_start(NOW, 12)).isoformat() == "2025-06-15T00:00:00+00:00"


def test_memory_forgets() -> None:
    clock = [0.0]
    memory: Memory[int] = Memory(max_entries=2, ttl_seconds=10, clock=lambda: clock[0])
    for key in "abc":
        memory.put(key, 1)
    assert (memory.get("a"), memory.get("c")) == (None, 1)
    memory.drop("c")
    clock[0] = 11
    assert (memory.get("b"), memory.get("c")) == (None, None)
