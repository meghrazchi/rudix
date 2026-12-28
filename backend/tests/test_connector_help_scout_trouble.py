"""Help Scout: refused, broken, and hostile answers, and lost sign-ins."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.help_scout import client as client_module
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_help_scout_support import USERS, Fake

PUBLIC = ItemAccessMode.public_in_source


def modes(items: dict[str, Any]) -> dict[str, str]:
    """What the articles allow, by title."""
    found = {}
    for item_id, item in items.items():
        if item_id.startswith("article:"):
            allowed = item.access
            names = [reader.provider_id for reader in allowed.readers]
            found[item.title] = names[0] if names else allowed.mode.value
    return found


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (402, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorPermissionError),
        (500, ConnectorProviderUnavailableError),
        (302, ConnectorProviderUnavailableError),
    ],
)
async def test_the_list_of_collections_fails(status: int, error: type[Exception]) -> None:
    fake = Fake()
    fake.on("/v1/collections", {}, status=status, location="https://evil.example.test/")
    with pytest.raises(error):
        await fake.full()
    assert {call.host for call in fake.calls} <= {"docsapi.helpscout.net", "api.helpscout.net"}


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"x-ratelimit-retry-after": "7"}, 7),
        ({"retry-after": "9"}, 9),
        ({"retry-after": "soon"}, 60),
    ],
)
async def test_a_limit(headers: dict[str, str], seconds: int) -> None:
    fake = Fake()
    fake.on("/v1/collections", {}, status=429, **headers)
    with pytest.raises(ConnectorRateLimitError) as caught:
        await fake.full()
    assert caught.value.retry_after_seconds == seconds


@pytest.mark.parametrize(
    "answer",
    [b"<html>", b"[1]", b"[" * 100_000, httpx.ConnectError("x"), {}, {"collections": {}}],
)
async def test_an_answer_that_cannot_be_used(answer: Any) -> None:
    fake = Fake()
    fake.on("/v1/collections", answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_the_app_secret_is_wrong() -> None:
    fake = Fake()
    credential = fake.credential()
    credential["service_account_json"] = {**fake.sim.key_fields(), "app_secret": "wrong-secret-1"}
    with pytest.raises(ConnectorAuthError, match="app ID or secret"):
        await fake.full(credential)


@pytest.mark.parametrize("token", [None, "", "bad\ntoken"])
async def test_no_usable_token(token: str | None) -> None:
    fake = Fake()
    fake.on("/v2/oauth2/token", {"access_token": token})
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_a_token_is_used_again_and_replaced_when_it_ends() -> None:
    fake = Fake()
    await fake.full()
    await fake.full()
    assert fake.sim.auth.issued == 1
    fake.sim.auth.expire()
    await fake.full()
    assert fake.sim.auth.issued == 2
    fake.sim.auth.end_access()
    with pytest.raises(ConnectorAuthError):
        await fake.full()


async def test_without_a_connection_nothing_is_remembered() -> None:
    fake = Fake()
    credential = fake.credential()
    del credential["connection_scope"]
    await fake.full(credential)
    await fake.full(credential)
    assert fake.sim.auth.issued > 1

    fake.sim.auth.expire()
    seen: list[str] = []

    def once(call: Any) -> httpx.Response | None:
        if call.path == "/v2/mailboxes" and not seen:
            seen.append(call.path)
            return httpx.Response(401, json={})
        return None

    fake.replace.append(once)
    # The token was fetched for an earlier request of the same call: one new one is asked for.
    await fake.full(credential)
    assert seen


@pytest.mark.parametrize(
    "credential",
    [{}, {"service_account_json": {"docs_api_key": "a b"}}, {"service_account_json": "x"}],
)
async def test_an_incomplete_sign_in(credential: dict[str, Any]) -> None:
    with pytest.raises(ConnectorAuthError):
        await Fake().full({**credential, "sources": ["docs"]})


@pytest.mark.parametrize(
    "settings",
    [
        {"sources": []},
        {"sources": "docs"},
        {"sources": ["inbox:x"]},
        {"sources": [7]},
        {"include_notes": "yes"},
        {"history_months": 0},
        {"history_months": True},
    ],
)
async def test_settings_are_checked(settings: dict[str, Any]) -> None:
    fake = Fake()
    with pytest.raises(ConnectorPermissionError):
        await fake.full(fake.credential(**settings))
    assert not fake.calls


async def test_there_are_no_separate_sources() -> None:
    fake = Fake()
    arguments = {**fake.arguments(), "provider_source_id": "docs"}
    with pytest.raises(ConnectorPermissionError):
        await fake.adapter.list_items(**arguments, cursor={})


@pytest.mark.parametrize(
    "path", ["/v2/users/me", "/v2/users", "/v2/mailboxes"], ids=["me", "users", "inboxes"]
)
async def test_the_app_may_not_read_the_account(path: str) -> None:
    fake = Fake()
    fake.on(path, {}, status=403)
    with pytest.raises(ConnectorPermissionError):
        await fake.full()


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/v2/users/me", {"id": 1}),
        ("/v2/users", {"_embedded": [], "page": {"totalPages": 1}}),
        ("/v2/users", {"_embedded": {"users": []}}),
        ("/v2/users", {"_embedded": {"users": []}, "page": {"totalPages": 9999}}),
    ],
)
async def test_a_broken_answer_about_the_account(path: str, answer: dict[str, Any]) -> None:
    fake = Fake()
    fake.on(path, answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_keys_of_two_accounts_open_nothing_private() -> None:
    fake = Fake()
    # Nobody who made the sites and collections, and no inbox of theirs, is in the app's account.
    fake.sim.users = {70: ("zed", "owner")}
    fake.sim.inboxes = {90: {"name": "Theirs", "members": [70]}}
    items, _ = await fake.full(fake.credential(sources=["docs"]))
    found = modes(items)
    assert found["Opening hours alpha"] == "public_in_source"
    assert found["Refund rules alpha"] == "unknown"
    assert found["Partner prices alpha"] == "unknown"


async def test_the_inbox_of_the_site_shows_the_account() -> None:
    fake = Fake()
    fake.sim.users = {70: ("zed", "owner")}
    items, _ = await fake.full(fake.credential(sources=["docs"]))
    assert modes(items)["Refund rules alpha"] == USERS


async def test_a_visibility_that_is_not_known_is_closed() -> None:
    fake = Fake()
    fake.sim.collections["c1"]["visibility"] = "secret"
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == "unknown"


@pytest.mark.parametrize("path", ["/v1/sites/s1", "/v1/sites/s1/restricted"])
async def test_a_site_that_cannot_be_read_is_not_public(path: str) -> None:
    fake = Fake()
    fake.on(path, {}, status=403)
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == USERS


@pytest.mark.parametrize(
    "path",
    ["/v1/collections/c1/categories", "/v1/categories/k2/articles"],
    ids=["the categories", "the articles of a category"],
)
async def test_categories_that_cannot_be_checked_close_the_collection(path: str) -> None:
    fake = Fake()
    fake.on(path, {}, status=403)
    items, _ = await fake.full()
    found = modes(items)
    assert found["Opening hours alpha"] == found["Partner prices alpha"] == USERS


async def test_a_category_that_cannot_be_read_closes_its_articles() -> None:
    fake = Fake()
    fake.on("/v1/categories/k1", {}, status=404)
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == USERS
    found = await fake.download(fake.sim.first)
    assert found.access.mode is not PUBLIC  # type: ignore[union-attr]


async def test_an_article_without_its_categories_is_not_public() -> None:
    fake = Fake()
    number = fake.sim.first.partition(":")[2]
    body = {"id": number, "status": "published", "collectionId": "c1", "name": "A", "text": "b"}
    fake.on(f"/v1/articles/{number}", {"article": body})
    found = await fake.download(fake.sim.first)
    assert found.access.mode is not PUBLIC  # type: ignore[union-attr]


@pytest.mark.parametrize("missing", ["status", "collectionId"])
async def test_an_article_that_does_not_say_enough_is_skipped(missing: str) -> None:
    fake = Fake()
    number = fake.sim.first.partition(":")[2]
    body = {"id": number, "status": "published", "collectionId": "c1"}
    del body[missing]
    fake.on(f"/v1/articles/{number}", {"article": body})
    with pytest.raises(ConnectorContentError):
        await fake.download(fake.sim.first)


@pytest.mark.parametrize(
    "items",
    [[{"id": "a b"}], [{"id": 1}]],
)
async def test_an_entry_without_a_usable_id_ends_the_run(items: list[dict[str, Any]]) -> None:
    for path, name in (
        ("/v1/collections", "collections"),
        ("/v1/collections/c2/articles", "articles"),
    ):
        fake = Fake()
        fake.on(path, {name: {"items": items, "pages": 1}})
        with pytest.raises(ConnectorProviderUnavailableError):
            await fake.full()


@pytest.mark.parametrize(
    "answer",
    [{"items": [{"id": "a b"}], "pages": 1}, {"items": [], "pages": 999}],
)
async def test_broken_categories_close_the_collection(answer: dict[str, Any]) -> None:
    fake = Fake()
    fake.on("/v1/collections/c1/categories", {"categories": answer})
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == USERS


async def test_a_category_over_several_pages() -> None:
    fake = Fake()
    fake.sim.paging.cap = 1000
    extra = [fake.sim._article("c1", f"Hidden {n}", "x", category="k2") for n in range(120)]
    items, _ = await fake.full()
    assert len(extra) == 120 and modes(items)["Hidden 119"] == USERS


async def test_an_answer_over_the_limit_is_asked_in_smaller_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 20_000)

    def large(call: Any) -> httpx.Response | None:
        if call.path.endswith("/c2/articles") and call.query["pageSize"] != "1":
            return httpx.Response(200, content=b" " * 30_000)
        return None

    fake.replace.append(large)
    items, _ = await fake.full()
    assert fake.sim.inside in items
    fake.on("/v1/collections/c2/articles", b" " * 30_000)
    items, _ = await fake.full()
    assert fake.sim.inside not in items and fake.sim.first in items


async def test_refused_lists_are_passed_over() -> None:
    fake = Fake()
    fake.on("/v1/collections/c2/articles", {}, status=403)
    fake.on("/v3/conversations", {}, status=403)
    items, _ = await fake.full()
    assert fake.sim.first in items and fake.sim.inside not in items
    assert not any(item_id.startswith("conversation:") for item_id in items)


@pytest.mark.parametrize("answer", [{"items": [], "pages": 400}, None])
async def test_a_list_that_does_not_end(answer: dict[str, Any] | None) -> None:
    fake = Fake()
    if answer is None:
        same = {"items": [{"id": "a1", "status": "published"}], "pages": 400}
        fake.on("/v1/collections/c2/articles", {"articles": same})
    else:
        fake.on("/v1/collections/c2/articles", {"articles": answer})
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_too_many_pages_and_items(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.connectors.providers.help_scout import walk

    monkeypatch.setattr(walk, "MAX_ITEMS", 2)
    with pytest.raises(ConnectorProviderUnavailableError, match="more items"):
        await Fake().full()
    monkeypatch.setattr(walk, "MAX_PAGES", 1)
    fake = Fake()
    fake.on("/v1/collections", {"collections": {"items": [], "pages": 2}})
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await fake.full()


def talks(next_link: Any) -> dict[str, Any]:
    links = {} if next_link is None else {"next": {"href": next_link}}
    return {"_embedded": {"conversations": []}, "_links": links}


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example.test/v3/conversations?cursor=a",
        "http://api.helpscout.net/v3/conversations?cursor=a",
        "https://api.helpscout.net/v2/conversations?cursor=a",
        "https://api.helpscout.net/v3/conversations",
        "https://[",
    ],
)
async def test_a_next_link_that_cannot_be_used(link: str) -> None:
    fake = Fake()
    fake.on("/v3/conversations", talks(link))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()
    assert all(call.host != "evil.example.test" for call in fake.calls)


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"_links": {}, "_embedded": []},
        {"_links": {}, "_embedded": {"conversations": [{"id": "1"}]}},
    ],
)
async def test_a_broken_list_of_conversations(answer: dict[str, Any]) -> None:
    fake = Fake()
    fake.on("/v3/conversations", answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_the_same_cursor_again() -> None:
    fake = Fake()
    fake.on("/v3/conversations", talks("https://api.helpscout.net/v3/conversations?cursor=a"))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_an_answer_that_is_another_conversation() -> None:
    fake = Fake()
    number = fake.sim.talk.partition(":")[2]
    fake.on(f"/v3/conversations/{number}", {"id": 1})
    with pytest.raises(ConnectorContentError):
        await fake.download(fake.sim.talk)


@pytest.mark.parametrize("answer", [{"_embedded": []}, {"_embedded": {"threads": []}}])
async def test_broken_threads(answer: dict[str, Any]) -> None:
    fake = Fake()
    number = fake.sim.talk.partition(":")[2]
    fake.on(f"/v3/conversations/{number}/threads", answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.download(fake.sim.talk)


async def test_a_new_token_that_is_refused_is_not_asked_for_again() -> None:
    fake = Fake()
    fake.on("/v2/users/me", {}, status=401)
    with pytest.raises(ConnectorAuthError):
        await fake.full()
    assert fake.sim.auth.issued == 1


@pytest.mark.parametrize("what", ["an article left", "no count", "a broken entry"])
async def test_a_private_category_that_changes_while_it_is_read(what: str) -> None:
    """An article can have moved to a page that was read already, so nothing is public."""
    fake = Fake()
    fake.sim.paging.cap = 1000
    for number in range(120):
        fake.sim._article("c1", f"Hidden {number}", "x", category="k2")

    def second_page(call: Any) -> httpx.Response | None:
        if call.path != "/v1/categories/k2/articles" or call.query["page"] != "2":
            return None
        body: dict[str, Any] = {"items": [], "pages": 2, "count": 120}
        if what == "no count":
            del body["count"]
        if what == "a broken entry":
            body |= {"items": [{"id": "a b"}], "count": 121}
        return httpx.Response(200, json={"articles": body})

    fake.replace.append(second_page)
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == USERS
    assert "public_in_source" not in modes(items).values()


async def test_a_list_of_categories_that_changes_while_it_is_read() -> None:
    fake = Fake()
    for number in range(60):
        fake.sim.categories[f"x{number}"] = {"collection": "c1", "visibility": "public"}
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == "public_in_source"
    rows = [{"id": f"x{number}"} for number in range(50)]

    def page(call: Any) -> httpx.Response | None:
        if call.path != "/v1/collections/c1/categories":
            return None
        shown = rows if call.query["page"] == "1" else rows[-1:]
        body = {"items": shown, "pages": 2, "count": 62}
        return httpx.Response(200, json={"categories": body})

    fake.replace.append(page)
    items, _ = await fake.full()
    assert modes(items)["Opening hours alpha"] == USERS
