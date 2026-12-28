"""What the Front connector lists, who may read it, and that private mail is never read."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from app.domains.connectors.providers.front.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.front.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorRateLimitError,
    MissingItem,
)
from tests.test_connector_front_support import (
    BOTH,
    CONNECTION,
    ORG,
    FakeFront,
    arguments,
    article,
    credential,
    delta,
    full,
    inbox,
    talk,
)

PUBLIC_AND_TEAM = credential(
    external_articles_for_everyone=True, internal_articles_for_all_teammates=True
)


def _readers(item: Any) -> list[str]:
    return [reader.provider_id for reader in item.access.readers]


async def _download(front: FakeFront, item_id: str, **settings: Any) -> Any:
    return await front.adapter().download_file_content(
        provider_item_id=item_id,
        mime_type="text/plain",
        decrypted_credential=credential(**settings),
    )


def _with_private_mail(front: FakeFront) -> None:
    front.conversations.update(
        cnv_2=talk("cnv_2"),
        cnv_3=talk("cnv_3", is_private=True),
        cnv_4=talk("cnv_4", type="discussion"),
        cnv_5=talk("cnv_5", status="deleted"),
        cnv_6=talk("cnv_6", updated_at=1),
        cnv_7=talk("cnv_7"),
    )
    front.membership.update(
        cnv_2=["inb_me"],
        cnv_3=["inb_sup"],
        cnv_4=["inb_sup"],
        cnv_5=["inb_sup"],
        cnv_6=["inb_sup"],
        cnv_7=["inb_sup", "inb_me"],
    )


async def test_contract_suite() -> None:
    assert PROVIDER_KEY == "front" and ADAPTER is not None
    assert REGISTRATION.oauth is not None and not REGISTRATION.oauth.default_scopes
    await run_adapter_contract_suite(
        FakeFront().adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


async def test_only_articles_by_default() -> None:
    front = FakeFront()
    items, cursor = await full(front.adapter(), credential(external_articles_for_everyone=True))

    assert set(items) == {"article:kba_1", "article:kba_2"}
    public, internal = items["article:kba_1"], items["article:kba_2"]
    assert public.access.mode is ItemAccessMode.public_in_source
    assert public.visibility == "org_wide"
    assert internal.access.mode is ItemAccessMode.unknown
    assert internal.visibility == "restricted"
    assert public.title == "Title kba_1"
    assert public.organization_id == UUID(ORG)
    assert public.source_url == "https://app.frontapp.com/open/kba_1"
    assert cursor["phase"] == "done" and set(cursor["known"]) == set(items)
    assert not any(path.startswith(("/inboxes", "/conversations")) for path in front.paths())


async def test_article_readers_follow_the_knowledge_base() -> None:
    front = FakeFront()
    front.categories = [
        {"id": "kbc_1", "is_hidden": False},
        {"id": "kbc_2", "is_hidden": True},
        {
            "id": "kbc_3",
            "is_hidden": False,
            "_links": {"related": {"parent_category": "https://x/knowledge_base_categories/kbc_2"}},
        },
        {
            "id": "kbc_4",
            "is_hidden": False,
            "_links": {"related": {"parent_category": "https://x/knowledge_base_categories/kbc_9"}},
        },
        {
            "id": "kbc_5",
            "is_hidden": False,
            "_links": {"related": {"parent_category": "https://x/knowledge_base_categories/kbc_5"}},
        },
        {
            "id": "kbc_6",
            "is_hidden": False,
            "_links": {"related": {"parent_category": "https://x/knowledge_base_categories/kbc_1"}},
        },
    ]
    front.articles = {
        f"kba_{n}": article(f"kba_{n}", category=f"kbc_{n}") for n in (1, 2, 3, 4, 5, 6, 7)
    }
    front.articles["kba_8"] = article("kba_8")
    front.articles["kba_9"] = article("kba_9", "knb_2")
    front.articles["kba_10"] = article("kba_10", status="draft")
    front.bases["knb_3"] = {"type": "external", "status": "unpublished"}
    front.bases["knb_4"] = {"type": "something new", "status": "published"}
    front.articles["kba_11"] = article("kba_11", "knb_3")
    front.articles["kba_12"] = article("kba_12", "knb_4")
    front.articles["kba_13"] = article("kba_13")
    del front.articles["kba_13"]["_links"]["related"]["category"]

    items, _ = await full(front.adapter(), PUBLIC_AND_TEAM)

    public = {key for key, item in items.items() if item.access.mode == "public_in_source"}
    # kba_13 names no category at all, which is not the same as having none.
    assert public == {"article:kba_1", "article:kba_6", "article:kba_8"}
    for number in (2, 3, 4, 5, 7, 9, 13):
        assert _readers(items[f"article:kba_{number}"]) == ["teammates"], number
    assert "article:kba_10" not in items and "article:kba_11" not in items
    assert items["article:kba_12"].access.mode is ItemAccessMode.unknown


async def test_an_external_base_may_ask_for_a_login() -> None:
    """Front has external knowledge bases with a login and does not report it."""
    front = FakeFront()
    items, _ = await full(front.adapter(), credential())
    assert _readers(items["article:kba_1"]) == ["teammates"]
    assert items["article:kba_1"].visibility == "restricted"
    found = await _download(front, "article:kba_1")
    assert [reader.provider_id for reader in found.access.readers] == ["teammates"]


async def test_private_mail_is_never_listed_or_read() -> None:
    front = FakeFront()
    _with_private_mail(front)
    # A crafted setting that names the individual inbox changes nothing.
    cred = credential(sources=["inb_sup", "inb_me"])

    items, _ = await full(front.adapter(), cred)

    # cnv_7 is shared too, but also in an individual inbox: not even its subject is taken.
    assert set(items) == {"conversation:cnv_1"}
    assert "/inboxes/inb_me/conversations" not in front.paths()
    for number in ("cnv_2", "cnv_3", "cnv_4", "cnv_5", "cnv_7"):
        assert await _download(front, f"conversation:{number}", sources=BOTH) is None, number
    read = [path for path in front.paths() if path.endswith(("/messages", "/comments"))]
    assert read == []
    assert not any("/teammates/" in path or path == "/conversations" for path in front.paths())


async def test_a_conversation_that_moves_to_private_mail_is_removed() -> None:
    front = FakeFront()
    adapter = front.adapter()
    cred = credential(sources=BOTH)
    _, cursor = await full(adapter, cred)
    front.membership["cnv_1"] = ["inb_sup", "inb_me"]
    front.conversations["cnv_1"]["updated_at"] = 4_000_000_001.0
    front.requests.clear()
    items, gone, _, _ = await delta(adapter, cred, cursor)
    assert (items, gone) == ({}, ["conversation:cnv_1"])
    assert not any(path.endswith("/messages") for path in front.paths())

    front.override["/conversations/cnv_1/inboxes"] = (404, {})
    assert (await full(adapter, cred))[0].keys() == {"article:kba_1", "article:kba_2"}


async def test_an_inbox_without_a_private_mark_counts_as_private() -> None:
    front = FakeFront()
    del front.inboxes["inb_sup"]["is_private"]
    items, _ = await full(front.adapter(), credential(sources=["inb_sup", "inb_gone"]))
    assert items == {}
    assert await _download(front, "conversation:cnv_1", sources=BOTH) is None
    found = await front.adapter().discover_sources(decrypted_credential=credential())
    assert [source.provider_source_id for source in found.sources] == ["knowledge_base"]


async def test_sources_offer_shared_inboxes_only() -> None:
    front = FakeFront()
    front.inboxes["inb_x"] = {"id": "inb_x", "name": " ", "is_private": False}
    adapter = front.adapter()
    found = await adapter.discover_sources(decrypted_credential=credential())
    assert [(s.provider_source_id, s.name) for s in found.sources] == [
        ("knowledge_base", "Knowledge base articles"),
        ("inb_sup", "Name of inb_sup"),
        ("inb_x", "inb_x"),
    ]
    found = await adapter.discover_sources(decrypted_credential=credential(), query=" INB_SUP")
    assert [s.provider_source_id for s in found.sources] == ["inb_sup"]


async def test_a_conversation_is_read_by_the_inbox_members() -> None:
    front = FakeFront()
    front.inboxes["inb_two"] = inbox("inb_two")
    front.membership["cnv_1"] = ["inb_sup", "inb_two"]
    items, _ = await full(front.adapter(), credential(sources=["inb_two", "inb_sup"]))

    item = items["conversation:cnv_1"]
    assert _readers(item) == ["inbox:inb_sup"]
    assert item.item_type == "thread" and item.title == "Broken cup"

    content, name, mime, *_ = found = await _download(
        front, "conversation:cnv_1", sources=["inb_two", "inb_sup"]
    )
    assert content.decode() == ("Broken cup\n\nCustomer (1970-01-01 00:00 UTC):\nIt leaks\n")
    assert (name, mime) == ("Broken cup.txt", "text/plain")
    assert [r.provider_id for r in found.access.readers] == ["inbox:inb_sup", "inbox:inb_two"]


async def test_comments_only_when_switched_on() -> None:
    front = FakeFront()
    content = (await _download(front, "conversation:cnv_1", sources=BOTH))[0].decode()
    assert "between us" not in content and "team talk" not in content
    assert "secret draft" not in content
    assert not any(path.endswith("/comments") for path in front.paths())

    front.messages.append({"id": "msg_4", "body": "", "is_draft": True, "text": "unsent"})
    front.messages.append({"id": "msg_5", "text": "plain answer", "created_at": "bad"})
    content = (await _download(front, "conversation:cnv_1", sources=BOTH, include_comments=True))[
        0
    ].decode()
    assert "Teammate [internal comment]" in content and "between us" in content
    assert "team talk" in content and "plain answer" in content
    assert "secret draft" not in content and "unsent" not in content


async def test_a_very_long_conversation_says_that_it_is_cut() -> None:
    front = FakeFront()
    front.messages = [{"id": f"msg_{n}", "body": "x", "created_at": n} for n in range(30)]
    front.page_size = 1
    content = (await _download(front, "conversation:cnv_1", sources=BOTH))[0]
    assert b"Only the first part" in content


async def test_article_download_carries_the_readers_of_now() -> None:
    front = FakeFront()
    front.articles["kba_1"]["name"] = "Opening/hours"
    front.articles["kba_1"]["content"] = "<p>Nine<script>bad()</script></p><table><tr><td>five"
    everyone = {"external_articles_for_everyone": True}
    content, name, *_ = found = await _download(front, "article:kba_1", **everyone)
    assert content.decode() == "Opening/hours\n\nNine\n\nfive\n"
    assert name == "Opening_hours.txt"
    assert found.access.mode is ItemAccessMode.public_in_source

    front.categories[0]["is_hidden"] = True
    found = await _download(front, "article:kba_1", **everyone)
    assert [r.provider_id for r in found.access.readers] == ["teammates"]


async def test_what_may_not_be_downloaded() -> None:
    front = FakeFront()
    for item_id in ("folder:x", "article:../me", "conversation:kba_1", "article"):
        assert await _download(front, item_id) is None
    assert await _download(front, "article:kba_1", sources=["inb_sup"]) is None
    assert await _download(front, "conversation:cnv_1") is None
    assert front.requests == []
    front.articles["kba_1"]["status"] = "draft"
    assert await _download(front, "article:kba_1") is None
    front.bases["knb_2"]["status"] = "unpublished"
    assert await _download(front, "article:kba_2") is None
    del front.bases["knb_2"]
    assert await _download(front, "article:kba_2") is None
    assert await _download(front, "conversation:cnv_1", sources=["inb_other"]) is None
    for item_id in ("article:kba_404", "conversation:cnv_404"):
        with pytest.raises(ConnectorContentError):
            await _download(front, item_id, sources=BOTH)
    # A merged conversation answers with a redirect, which is not followed.
    front.override["/conversations/cnv_1"] = (301, {"location": "https://evil.example.test/"})
    with pytest.raises(ConnectorContentError):
        await _download(front, "conversation:cnv_1", sources=BOTH)


async def test_delta_reports_changes_only() -> None:
    front = FakeFront()
    adapter = front.adapter()
    cred = credential(sources=BOTH)
    first, cursor = await full(adapter, cred)
    front.requests.clear()

    items, gone, cursor, needed = await delta(adapter, cred, cursor)
    assert (items, gone, needed) == ({}, [], False)
    assert not any(path.startswith("/knowledge_base_articles/") for path in front.paths())

    front.articles["kba_1"].update(content="<p>new</p>", updated_at=4_000_000_001.0)
    front.conversations["cnv_1"]["updated_at"] = 4_000_000_001.0
    items, gone, cursor, _ = await delta(adapter, cred, cursor)
    assert set(items) == {"article:kba_1", "conversation:cnv_1"} and gone == []
    for item_id, item in items.items():
        assert item.content_hash != first[item_id].content_hash
    again, _ = await full(adapter, cred)
    assert {k: v.content_hash for k, v in items.items()} == {
        k: again[k].content_hash for k in items
    }

    front.articles["kba_1"]["status"] = "draft"
    front.articles["kba_1"]["updated_at"] = 4_000_000_002.0
    del front.articles["kba_2"]
    front.membership["cnv_1"] = ["inb_me"]
    items, gone, cursor, needed = await delta(adapter, cred, cursor)
    assert (items, needed) == ({}, False)
    assert gone == ["article:kba_1", "article:kba_2", "conversation:cnv_1"]
    assert cursor["known"] == {}


async def test_delta_keeps_what_the_list_only_skipped() -> None:
    front = FakeFront()
    adapter = front.adapter()
    cred = credential(sources=BOTH)
    _, cursor = await full(adapter, cred)
    front.override["/inboxes/inb_sup/conversations"] = {"_results": []}
    items, gone, cursor, _ = await delta(adapter, cred, cursor)
    assert (items, gone) == ({}, [])
    assert "conversation:cnv_1" in cursor["known"]

    # What cannot be read now is not known to be gone.
    front.override["/conversations/cnv_1"] = httpx_too_large()
    _, gone, cursor, _ = await delta(adapter, cred, cursor)
    assert gone == [] and "conversation:cnv_1" in cursor["known"]


def httpx_too_large() -> Any:
    import httpx

    return httpx.Response(200, content=b" " * (10 * 1024 * 1024 + 1))


async def test_an_article_too_large_to_read_keeps_what_is_stored() -> None:
    front = FakeFront()
    adapter = front.adapter()
    _, cursor = await full(adapter, credential())
    front.articles["kba_1"]["updated_at"] = 4_000_000_001.0
    front.articles["kba_3"] = article("kba_3")
    for number in ("kba_1", "kba_3"):
        front.override[f"/knowledge_base_articles/{number}/content"] = httpx_too_large()
    items, gone, after, _ = await delta(adapter, credential(), cursor)
    assert (items, gone) == ({}, [])
    assert after["known"] == cursor["known"]


async def test_an_article_without_a_time_is_read_every_time() -> None:
    front = FakeFront()
    front.articles["kba_1"].pop("updated_at")
    adapter = front.adapter()
    _, cursor = await full(adapter, credential())
    items, _, cursor, _ = await delta(adapter, credential(), cursor)
    assert items == {}
    front.articles["kba_1"]["content"] = "<p>edited</p>"
    items, _, _, _ = await delta(adapter, credential(), cursor)
    assert set(items) == {"article:kba_1"}


async def test_a_delta_that_misses_very_much_asks_for_a_full_pass() -> None:
    front = FakeFront()
    front.articles = {f"kba_{n}": article(f"kba_{n}") for n in range(30)}
    adapter = front.adapter()
    _, cursor = await full(adapter, credential())
    front.articles = {}
    items, gone, _, needed = await delta(adapter, credential(), cursor)
    assert (items, gone, needed) == ({}, [], True)


async def test_removals_are_confirmed_over_several_pages() -> None:
    front = FakeFront()
    front.articles = {f"kba_{n}": article(f"kba_{n}") for n in range(40)}
    adapter = front.adapter()
    _, cursor = await full(adapter, credential())
    for number in range(15):
        del front.articles[f"kba_{number}"]
    _, gone, cursor, needed = await delta(adapter, credential(), cursor)
    assert (len(gone), needed, len(cursor["known"])) == (15, False, 25)


async def test_many_empty_tasks_are_walked_over_several_pages() -> None:
    front = FakeFront()
    front.bases = {f"knb_{n}": {"type": "internal", "status": "unpublished"} for n in range(12)}
    front.bases["knb_99"] = {"type": "external", "status": "published"}
    front.articles = {"kba_1": article("kba_1", "knb_99")}
    items, _ = await full(front.adapter(), credential())
    assert set(items) == {"article:kba_1"}


@pytest.mark.parametrize("cursor", [{}, {"phase": "done", "company": "cmp_2", "known": {}}])
async def test_a_delta_without_a_usable_cursor_asks_for_a_full_pass(cursor: dict) -> None:
    page = await FakeFront().adapter().delta_sync(**arguments(credential(), cursor))
    assert page.full_pass_needed and page.items == []


async def test_find_gone() -> None:
    front = FakeFront()
    _with_private_mail(front)
    ids = [
        "article:kba_1",
        "article:kba_9",
        "conversation:cnv_1",
        "conversation:cnv_7",
        "conversation:cnv_6",
        "thing:1",
    ]
    items = [MissingItem(item_id, "record") for item_id in ids]
    adapter = front.adapter()
    gone = await adapter.find_gone(
        items=items, provider_source_id=None, decrypted_credential=credential(sources=BOTH)
    )
    assert gone == set(ids) - {"article:kba_1", "conversation:cnv_1"}

    front.override["/conversations/cnv_1"] = httpx_too_large()
    gone = await adapter.find_gone(
        items=items[2:3], provider_source_id=None, decrypted_credential=credential(sources=BOTH)
    )
    assert gone == set()


async def test_group_members_are_teammates_only() -> None:
    front = FakeFront()
    front.teammates.append({"id": "tea_4", "type": "user", "is_blocked": False, "email": 5})
    front.teammates.append({"id": "tea_5", "type": "user"})
    groups = ["teammates", "inbox:inb_sup", "inbox:inb_me", "inbox:inb_gone", "inbox:../x", "other"]
    found = await front.adapter().fetch_group_members(
        group_ids=groups, decrypted_credential=credential()
    )
    members = {g.group_id: [(m.provider_id, m.email) for m in g.members] for g in found}
    people = [("tea_1", "tea_1@example.test"), ("tea_4", None)]
    assert members == {
        "teammates": people,
        "inbox:inb_sup": people,
        "inbox:inb_me": [],
        "inbox:inb_gone": [],
    }


async def test_a_group_that_cannot_be_read_is_left_out() -> None:
    front = FakeFront()
    front.override["/teammates"] = (403, {})
    found = await front.adapter().fetch_group_members(
        group_ids=["teammates", "inbox:inb_sup"], decrypted_credential=credential()
    )
    assert [group.group_id for group in found] == ["inbox:inb_sup"]


async def test_a_connection_has_no_separate_sources() -> None:
    adapter = FakeFront().adapter()
    with pytest.raises(ConnectorPermissionError):
        await adapter.list_items(**arguments(credential(), {}, provider_source_id="x"))


async def test_a_page_stays_below_the_limit_of_a_minute() -> None:
    """Many conversations that may not be read cost a request each and give no item. With more
    than 120 requests in one page, every try would end at the limit and start over."""
    front = FakeFront()
    front.conversations = {f"cnv_{n}": talk(f"cnv_{n}") for n in range(200)}
    front.membership = {key: ["inb_sup", "inb_me"] for key in front.conversations}
    adapter, cred = front.adapter(), credential(sources=["inb_sup"])
    cursor: dict = {}
    while True:
        front.requests.clear()
        page = await adapter.list_items(**arguments(cred, cursor, page_size=100))
        assert page.items == [] and len(front.requests) < 60
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert cursor["phase"] == "done"


async def test_groups_wait_for_the_next_minute(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) == 1:
            del front.override["/teammates"]

    monkeypatch.setattr("asyncio.sleep", sleep)
    front = FakeFront()
    groups = {"group_ids": ["inbox:inb_sup", "teammates"], "decrypted_credential": credential()}
    front.override["/teammates"] = (429, {"retry-after": "30"})
    found = await front.adapter().fetch_group_members(**groups)
    assert [group.group_id for group in found] == groups["group_ids"] and waited == [30]
    # Neither a long pause nor many short ones.
    front.override["/inboxes/inb_sup"] = (429, {"retry-after": "900"})
    with pytest.raises(ConnectorRateLimitError):
        await front.adapter().fetch_group_members(**groups)
    assert waited == [30]
    front.override["/inboxes/inb_sup"] = (429, {})
    with pytest.raises(ConnectorRateLimitError):
        await front.adapter().fetch_group_members(**groups)
    assert waited == [30, 60, 60]
