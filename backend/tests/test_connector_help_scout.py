"""Help Scout: what is listed and read, and who may read it."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.help_scout import access, normalizer
from app.domains.connectors.providers.help_scout.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.help_scout.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
    MissingItem,
)
from tests.test_connector_help_scout_support import ACCOUNT, CONNECTION, INBOX, ORG, USERS, Fake

PUBLIC = ItemAccessMode.public_in_source


def readers(found: ItemAccess | None) -> list[str]:
    assert found is not None and found.mode is ItemAccessMode.restricted
    return [reader.provider_id for reader in found.readers]


def article(fake: Fake, item_id: str) -> dict[str, Any]:
    return fake.sim._art(item_id)


async def test_contract_suite() -> None:
    fake = Fake()
    assert PROVIDER_KEY == "help_scout" and ADAPTER.listing_may_omit
    assert REGISTRATION.sign_in is not None and REGISTRATION.oauth is None
    await run_adapter_contract_suite(
        fake.adapter, organization_id=ORG, connection_id=CONNECTION, credential=fake.credential()
    )


async def test_sources_try_both_keys() -> None:
    fake = Fake()
    page = await fake.adapter.discover_sources(decrypted_credential=fake.credential())
    assert [source.provider_source_id for source in page.sources] == [
        "docs",
        "inbox:11",
        "inbox:12",
        "inbox:13",
    ]
    assert {call.host for call in fake.calls} == {"docsapi.helpscout.net", "api.helpscout.net"}
    fake.on("/v2/mailboxes", {"_embedded": {"mailboxes": [{"id": 7}]}, "page": {"totalPages": 1}})
    found = await fake.adapter.discover_sources(
        decrypted_credential=fake.credential(), query="inbox 7"
    )
    assert [source.name for source in found.sources] == ["Inbox 7"]
    fake.on("/v1/collections", {}, status=403)
    with pytest.raises(ConnectorPermissionError):
        await fake.adapter.discover_sources(decrypted_credential=fake.credential())


async def test_docs_are_the_default() -> None:
    fake = Fake()
    credential = fake.credential()
    del credential["sources"]
    items, _ = await fake.full(credential)
    assert items and all(item_id.startswith("article:") for item_id in items)
    assert not any(call.path.startswith("/v3/") for call in fake.calls)


async def test_who_reads_what() -> None:
    fake = Fake()
    items, _ = await fake.full()
    modes = {item.title: item.access for item in items.values()}
    assert modes["Opening hours alpha"] is not None
    assert modes["Opening hours alpha"].mode is PUBLIC
    # A private category, a private collection, and a site behind a sign-in.
    for title in ("Partner prices alpha", "Refund rules alpha", "For customers alpha"):
        assert readers(modes[title]) == [USERS]
    assert readers(modes["Broken cup alpha"]) == [f"{INBOX}11"]
    assert readers(modes["Big order alpha"]) == [f"{INBOX}12"]
    assert "Unfinished" not in modes and "Junk" not in modes and "Half written" not in modes
    web = items[fake.sim.talk].source_url
    assert web is not None and web.startswith("https://secure.helpscout.net/conversation/")


async def test_download_of_an_article() -> None:
    fake = Fake()
    found = await fake.download(fake.sim.first)
    assert isinstance(found, Download) and found.access.mode is PUBLIC
    assert found[0] == b"Opening hours alpha\n\nNine to five alpha\n"
    assert readers((await fake.download(fake.sim.limited)).access) == [USERS]  # type: ignore[union-attr]
    assert readers((await fake.download(fake.sim.inside)).access) == [USERS]  # type: ignore[union-attr]
    article(fake, fake.sim.first)["status"] = "notpublished"
    assert await fake.download(fake.sim.first) is None


async def test_access_is_read_again_with_the_text() -> None:
    fake = Fake()
    await fake.full()
    fake.sim.collections["c1"]["visibility"] = "private"
    found = await fake.download(fake.sim.first)
    assert isinstance(found, Download) and readers(found.access) == [USERS]


@pytest.mark.parametrize(
    ("notes", "said"), [(False, False), (True, True)], ids=["without notes", "with notes"]
)
async def test_download_of_a_conversation(notes: bool, said: bool) -> None:
    fake = Fake()
    number = int(fake.sim.talk.partition(":")[2])
    fake.sim._thread(number, "note", "between us")
    fake.sim._thread(number, "lineitem", "assigned")
    fake.sim._thread(number, "message", "unsent", state="draft")
    fake.sim._thread(number, "message", "We send one")
    found = await fake.download(fake.sim.talk, fake.credential(include_notes=notes))
    assert isinstance(found, Download) and readers(found.access) == [f"{INBOX}11"]
    text = found[0].decode()
    assert "Customer (" in text and "It leaks alpha" in text and "We send one" in text
    assert ("between us" in text) is said
    assert "unsent" not in text and "assigned" not in text


async def test_a_long_conversation_keeps_the_newest_part() -> None:
    fake = Fake()
    number = int(fake.sim.talk.partition(":")[2])
    for index in range(1100):
        fake.sim._thread(number, "message", f"reply{index}x")
    text = (await fake.download(fake.sim.talk))[0].decode()  # type: ignore[index]
    assert "reply1099x" in text and "reply0x" not in text
    assert "newest part" in text


@pytest.mark.parametrize(
    "item_id", ["article:../x", "conversation:12a", "ticket:1", "conversation:", "article:"]
)
async def test_unknown_ids_are_not_asked_about(item_id: str) -> None:
    fake = Fake()
    assert await fake.download(item_id) is None
    assert not fake.calls


async def test_what_is_not_chosen_is_not_read() -> None:
    fake = Fake()
    assert await fake.download(fake.sim.first, fake.credential(sources=["inbox:11"])) is None
    assert await fake.download(fake.sim.talk, fake.credential(sources=["docs"])) is None
    fake.sim._talk(fake.sim.talk)["mailboxId"] = 13
    assert await fake.download(fake.sim.talk) is None
    fake.sim._talk(fake.sim.sale)["status"] = "spam"
    assert await fake.download(fake.sim.sale) is None


async def test_an_item_that_is_gone() -> None:
    fake = Fake()
    with pytest.raises(ConnectorContentError):
        await fake.download("article:a999")


async def test_changes_and_a_repeat() -> None:
    fake = Fake()
    items, cursor = await fake.full()
    again, cursor, full_needed = await fake.delta(cursor)
    assert not full_needed and set(again) == set(items)
    for item_id, delta in again.items():
        assert delta.item is not None and not delta.is_deleted
        assert delta.item.content_hash == items[item_id].content_hash
    fake.sim.edit()
    changed, cursor, _ = await fake.delta(cursor)
    for item_id in (fake.sim.first, fake.sim.talk):
        assert changed[item_id].item.content_hash != items[item_id].content_hash  # type: ignore[union-attr]
    fake.sim.delete()
    removed, cursor, _ = await fake.delta(cursor)
    assert {item_id for item_id, item in removed.items() if item.is_deleted} == {
        fake.sim.first,
        fake.sim.inside,
        fake.sim.talk,
        fake.sim.sale,
    }
    assert fake.sim.talk not in cursor["known"]


async def test_an_item_the_list_left_out_gets_todays_readers() -> None:
    fake = Fake()
    items, cursor = await fake.full()
    fake.on("/v1/collections/c1/articles", {"articles": {"items": [], "pages": 1}})
    fake.on("/v3/conversations", {"_embedded": {"conversations": []}, "_links": {}})
    fake.sim.collections["c1"]["visibility"] = "private"
    fake.sim._talk(fake.sim.talk)["mailboxId"] = 12
    found, cursor, _ = await fake.delta(cursor)
    for item_id, group in ((fake.sim.first, USERS), (fake.sim.talk, f"{INBOX}12")):
        item = found[item_id].item
        assert item is not None and readers(item.access) == [group]
        assert item.content_hash == items[item_id].content_hash
        assert item_id in cursor["known"]


async def test_an_item_that_nothing_is_clear_about_stays_as_it_is() -> None:
    fake = Fake()
    _, cursor = await fake.full()
    fake.on("/v1/collections/c1/articles", {"articles": {"items": [], "pages": 1}})
    fake.on("/v1/articles/" + fake.sim.first.partition(":")[2], {}, status=400)
    found, cursor, _ = await fake.delta(cursor)
    assert fake.sim.first not in found and fake.sim.second in found
    assert fake.sim.first in cursor["known"]


@pytest.mark.parametrize("change", ["unpublished", "deleted conversation"])
async def test_an_item_that_goes_while_it_is_asked_about(change: str) -> None:
    fake = Fake()
    _, cursor = await fake.full()
    article_id = change == "unpublished"
    item_id = fake.sim.first if article_id else fake.sim.talk
    asked = []

    def second_time(call: Any) -> None:
        if call.path.rpartition("/")[2] == item_id.partition(":")[2]:
            asked.append(call.path)
            if len(asked) == 2 and article_id:
                article(fake, item_id)["status"] = "notpublished"
            elif len(asked) == 2:
                fake.sim._talk(item_id)["state"] = "deleted"

    fake.replace.append(second_time)
    fake.on("/v1/collections/c1/articles", {"articles": {"items": [], "pages": 1}})
    fake.on("/v3/conversations", {"_embedded": {"conversations": []}, "_links": {}})
    found, _, _ = await fake.delta(cursor)
    assert item_id not in found


@pytest.mark.parametrize("status", [403, 404])
async def test_a_refused_list_closes_its_items(status: int) -> None:
    fake = Fake()
    items, cursor = await fake.full()
    fake.on("/v1/collections/c2/articles", {}, status=status)
    fake.on("/v3/conversations", {}, status=status)
    found, cursor, full_needed = await fake.delta(cursor)
    revoked = {item_id for item_id, item in found.items() if item.permission_revoked}
    talks = {item_id for item_id in items if item_id.startswith("conversation:")}
    assert revoked == {fake.sim.inside, *talks} and not full_needed
    assert not revoked & set(cursor["known"]) and fake.sim.first in cursor["known"]


async def test_refused_items_are_closed_even_when_the_rest_needs_a_full_pass() -> None:
    fake = Fake()
    _, cursor = await fake.full()
    cursor["known"] |= {f"article:b{number}": "c:c1" for number in range(100)}
    cursor["known"] |= {f"article:d{number}": "c:c2" for number in range(100)}
    fake.on("/v1/collections/c2/articles", {}, status=403)
    found, _, full_needed = await fake.delta(cursor)
    revoked = [item_id for item_id, item in found.items() if item.permission_revoked]
    assert full_needed and len(revoked) == 101
    assert not any(item.is_deleted for item in found.values())


@pytest.mark.parametrize("status", [429, 503])
async def test_a_list_in_trouble_closes_nothing(status: int) -> None:
    fake = Fake()
    _, cursor = await fake.full()
    fake.on("/v1/collections/c2/articles", {}, status=status)
    with pytest.raises((ConnectorRateLimitError, ConnectorProviderUnavailableError)):
        await fake.delta(cursor)


async def test_a_delta_that_cannot_be_trusted_asks_for_a_full_pass() -> None:
    fake = Fake()
    _, cursor = await fake.full()
    assert (await fake.delta({}))[2]
    assert (await fake.delta({**cursor, "company": "other"}))[2]
    cursor["known"] |= {f"article:b{number}": "c:c1" for number in range(100)}
    found, _, full_needed = await fake.delta(cursor)
    assert full_needed and not any(item.is_deleted for item in found.values())


async def test_find_gone() -> None:
    fake = Fake()
    sim = fake.sim
    article(fake, sim.second)["status"] = "notpublished"
    fake.on("/v1/articles/" + sim.limited.partition(":")[2], {}, status=400)
    old = fake.sim._talk(sim.sale)
    old["createdAt"] = old["waiting"] = "2001-01-01T00:00:00Z"
    ids = [sim.first, sim.second, sim.limited, "article:a999", sim.talk, sim.sale]
    ids += ["conversation:999", "nonsense:1"]
    items = [MissingItem(item_id, "thread") for item_id in ids]
    gone = await fake.adapter.find_gone(
        items=items, provider_source_id=None, decrypted_credential=fake.credential()
    )
    assert gone == {sim.second, "article:a999", sim.sale, "conversation:999", "nonsense:1"}
    nothing = await fake.adapter.find_gone(
        items=[MissingItem(sim.talk, "thread"), MissingItem(sim.first, "wiki_page")],
        provider_source_id=None,
        decrypted_credential=fake.credential(sources=["docs"]),
    )
    assert nothing == {sim.talk}
    only_talk = await fake.adapter.find_gone(
        items=[MissingItem(sim.first, "wiki_page")],
        provider_source_id=None,
        decrypted_credential=fake.credential(sources=["inbox:11"]),
    )
    assert only_talk == {sim.first}


async def test_groups_are_the_users_who_accepted() -> None:
    fake = Fake()
    groups = await fake.adapter.fetch_group_members(
        group_ids=[USERS, f"{INBOX}11", f"{INBOX}99", "inbox:7:11", "users:7", "other"],
        decrypted_credential=fake.credential(),
    )
    found = {group.group_id: [m.provider_id for m in group.members] for group in groups}
    assert found.pop(USERS) == ["1", "2", "3"] and found.pop(f"{INBOX}11") == ["1", "2"]
    # Groups of another account have nobody, whoever is in the account now.
    assert found == {f"{INBOX}99": [], "inbox:7:11": [], "users:7": [], "other": []}
    assert groups[0].members[0].email == "vera@alpha.example.test"
    assert await fake.adapter.fetch_group_members(group_ids=[], decrypted_credential={}) == []


async def test_a_group_that_cannot_be_read_is_left_out() -> None:
    fake = Fake()
    fake.on("/v2/users", {}, status=403)
    groups = await fake.adapter.fetch_group_members(
        group_ids=[USERS], decrypted_credential=fake.credential()
    )
    assert groups == []


def test_only_accepted_users_with_a_known_role() -> None:
    base = {"type": "user", "lastVisit": "2024-01-01T00:00:00Z", "role": "Admin"}
    rows: list[dict[str, Any]] = [
        {**base, "id": 1, "email": "x" * 400},
        {**base, "id": 2, "type": "team"},
        {**base, "id": 3, "lastVisit": None},
        {**base, "id": 4, "role": "robot"},
        {**base, "id": 5, "role": None},
        {**base, "id": "6"},
    ]
    assert [(p.provider_id, p.email) for p in access.people(rows)] == [("1", None)]
    assert access.article_access("unknown", ACCOUNT).mode is ItemAccessMode.unknown


@pytest.mark.parametrize(
    "site",
    [
        {"status": "inactive", "hasPublicSite": True},
        {"status": "active", "hasPublicSite": False},
        {"status": "active"},
    ],
)
def test_a_site_is_open_only_when_everything_says_so(site: dict[str, Any]) -> None:
    assert not access.is_open_site(site, {"enabled": False})
    assert not access.is_open_site({"status": "active", "hasPublicSite": True}, {})


def test_text_from_markup() -> None:
    html = "<style>x{}</style><p>One\xa0\xa0two</p>\n \n<table><tr><td>a</td><td><b>b</b></td></tr></table>"
    assert normalizer.html_to_text(html) == "One two\n\n a b"
    assert "kept" in normalizer.html_to_text("kept <![x")
    assert normalizer.moment("yesterday") is None
    assert normalizer.moment("2024-01-01T00:00:00") is None
    long = normalizer.article_text({"name": "T", "text": "x" * 1_200_000})
    assert long.endswith("[truncated]\n")


@pytest.mark.parametrize(
    "address", ["http://docs.example.test/a", "https://[", "x" * 3000, None, "/relative"]
)
def test_only_https_links_are_kept(address: str | None) -> None:
    assert normalizer._link(address, "fallback") == "fallback"


def test_a_parser_that_gives_up_keeps_what_it_read(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(self: Any) -> None:
        raise AssertionError("broken declaration")

    monkeypatch.setattr(normalizer._Text, "close", fail)
    assert normalizer.html_to_text("<p>kept</p>") == "kept"


async def test_other_keys_during_a_pass() -> None:
    """What one account listed is never finished or compared with another account."""
    fake = Fake()
    page = await fake.adapter.list_items(**fake.arguments(), cursor={})
    cursor = {**(page.next_cursor or {}), "company": "7"}
    with pytest.raises(ConnectorPermissionError, match="account changed"):
        await fake.adapter.list_items(**fake.arguments(), cursor=cursor)
    fake.calls.clear()
    answer = await fake.adapter.delta_sync(**fake.arguments(), cursor=cursor)
    assert answer.full_pass_needed and not answer.items
    # The account of the keys is remembered during a run.
    assert not [call for call in fake.calls if call.path == "/v2/users/me"]


@pytest.mark.parametrize("site", ["open", "inactive", "not public", "sign-in"])
@pytest.mark.parametrize("collection", ["public", "private", "secret"])
@pytest.mark.parametrize("category", ["public", "private", "both", "none"])
async def test_public_needs_all_of_site_collection_and_category(
    site: str, collection: str, category: str
) -> None:
    """In the listing and with the text; when in doubt an article is less open, never more."""
    fake = Fake()
    fake.sim.sites["s1"].update(
        status="inactive" if site == "inactive" else "active",
        hasPublicSite=site != "not public",
        restricted=site == "sign-in",
    )
    fake.sim.collections["c1"]["visibility"] = collection
    chosen = {"public": ["k1"], "private": ["k2"], "both": ["k1", "k2"], "none": []}[category]
    article(fake, fake.sim.first)["categories"] = chosen
    items, _ = await fake.full()
    found = await fake.download(fake.sim.first)
    assert isinstance(found, Download)
    for access_found in (items[fake.sim.first].access, found.access):
        assert access_found is not None
        if collection == "secret":
            assert access_found.mode is ItemAccessMode.unknown
        elif (site, collection) == ("open", "public") and category in ("public", "none"):
            assert access_found.mode is PUBLIC
        else:
            assert readers(access_found) == [USERS]


async def test_an_unpublished_entry_of_a_list_is_left_out() -> None:
    fake = Fake()
    rows = [{"id": "a1", "status": "notpublished"}]
    fake.on("/v1/collections/c2/articles", {"articles": {"items": rows, "pages": 1}})
    items, _ = await fake.full()
    assert "article:a1" not in items


@pytest.mark.parametrize(
    ("status", "gone"), [(403, True), (404, True), (400, False)], ids=["403", "404", "unclear"]
)
async def test_find_gone_asks_the_list_of_an_item(status: int, gone: bool) -> None:
    fake = Fake()
    sim = fake.sim
    fake.on("/v1/collections/c1/articles", {}, status=status)
    fake.on("/v3/conversations", {}, status=status)
    ids = [sim.first, sim.second, sim.inside, sim.talk]
    found = await fake.adapter.find_gone(
        items=[MissingItem(item_id, "thread") for item_id in ids],
        provider_source_id=None,
        decrypted_credential=fake.credential(),
    )
    assert found == ({sim.first, sim.second, sim.talk} if gone else set())
    asked = [call for call in fake.calls if call.path == "/v1/collections/c1/articles"]
    assert len(asked) == 1


async def test_find_gone_waits_for_a_list_in_trouble() -> None:
    fake = Fake()
    fake.on("/v1/collections/c1/articles", {}, status=503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter.find_gone(
            items=[MissingItem(fake.sim.first, "wiki_page")],
            provider_source_id=None,
            decrypted_credential=fake.credential(),
        )


@pytest.mark.parametrize("path", ["/v2/mailboxes/11", "/v3/conversations"])
async def test_a_refused_inbox_has_no_readers(path: str) -> None:
    fake = Fake()
    fake.on(path, {}, status=403)
    groups = await fake.adapter.fetch_group_members(
        group_ids=[f"{INBOX}11"], decrypted_credential=fake.credential()
    )
    assert [(group.group_id, group.members) for group in groups] == [(f"{INBOX}11", ())]


async def test_an_unclear_answer_about_an_inbox_keeps_its_readers() -> None:
    fake = Fake()
    fake.on("/v3/conversations", {}, status=400)
    groups = await fake.adapter.fetch_group_members(
        group_ids=[f"{INBOX}11"], decrypted_credential=fake.credential()
    )
    assert groups == []


async def test_an_unclear_refusal_of_a_list_closes_nothing() -> None:
    fake = Fake()
    items, cursor = await fake.full()
    fake.on("/v1/collections/c2/articles", {}, status=400)
    fake.on("/v3/conversations", {}, status=422)
    found, cursor, full_needed = await fake.delta(cursor)
    assert not full_needed
    assert not any(item.permission_revoked or item.is_deleted for item in found.values())
    assert set(cursor["known"]) == set(items)
