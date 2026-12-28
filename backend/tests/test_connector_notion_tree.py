"""What was chosen in Notion, what is below it, and the list to choose from."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.notion.adapter import NotionConnectorAdapter, _scope_of
from app.domains.connectors.providers.notion.http import NotionHttp, NotionNotFoundError
from app.domains.connectors.providers.notion.tree import (
    Choice,
    Parents,
    Tree,
    read_choice,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    MissingItem,
)

TOP = {"type": "workspace", "workspace": True}
CREDENTIAL = {"access_token": "x", "connection_scope": "c1"}


def entry(entry_id: str, parent: Any = TOP, kind: str = "page", **more: Any) -> dict[str, Any]:
    title = [{"plain_text": more.pop("title", entry_id.upper())}]
    names = (
        {"title": title}
        if kind == "database"
        else {"properties": {"Name": {"type": "title", "title": title}}}
    )
    return {"object": kind, "id": entry_id, "parent": parent, "url": "", **names, **more}


def on_page(page_id: str) -> dict[str, Any]:
    return {"type": "page_id", "page_id": page_id}


def in_table(database_id: str) -> dict[str, Any]:
    return {"type": "database_id", "database_id": database_id}


class FakeNotion:
    """Entries by path, and the pages of the search."""

    def __init__(self, *entries: dict[str, Any], **paths: Any) -> None:
        self.entries: dict[str, Any] = {one["id"]: one for one in entries}
        self.searches: list[list[dict[str, Any]]] = [list(entries)]
        self.calls: list[str] = []
        self.bodies: list[dict[str, Any]] = []

    async def __call__(self, method: str, token: str, path: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(path)
        if path == "/search":
            body = kwargs["json"]
            self.bodies.append(body)
            if body.get("filter"):
                return {"results": []}
            number = int(body.get("start_cursor", 0))
            more = number + 1 < len(self.searches)
            following = str(number + 1) if more else None
            return {
                "results": self.searches[number],
                "has_more": more,
                "next_cursor": following,
            }
        if path.endswith("/query"):
            return {"results": []}
        found = self.entries.get(path.split("/")[2])
        if found is None:
            raise NotionNotFoundError("not there")
        if isinstance(found, Exception):
            raise found
        return found  # type: ignore[no-any-return]

    def http(self, monkeypatch: pytest.MonkeyPatch, cls: type[NotionHttp] = NotionHttp) -> Any:
        http = cls()
        monkeypatch.setattr(http, "_call", self)
        return http


def test_a_choice_from_the_list_and_older_ones() -> None:
    assert read_choice({}, None).is_all
    assert read_choice({"page_ids": "x", "database_ids": None}, None).is_all
    chosen = read_choice({"page_ids": ["page:A-1", "database:b", "c"], "database_ids": ["d"]}, None)
    assert chosen == Choice(("A-1", "c"), ("d", "b"), frozenset({"a1", "b"}))
    assert read_choice({"page_ids": ["c"]}, "page:z").pages == ("z",)
    # An entry with everything below it is another choice than the entry alone.
    scopes = [_scope_of({"page_ids": [one]}, None) for one in ("a", "page:a")]
    assert scopes == ["pages a databases ", "pages page:a databases "]


@pytest.mark.parametrize(
    ("above", "holds"),
    [
        (TOP, False),
        (on_page("root"), True),
        (on_page("ro-ot"), True),
        (on_page("middle"), True),
        ({"type": "block_id", "block_id": "column"}, True),
        (in_table("table"), False),
        (on_page("hidden"), False),
        (on_page("refused"), None),
        (on_page("odd"), None),
        (on_page("circle"), None),
        (None, None),
        ({"type": "data_source_id", "data_source_id": "x"}, None),
        ({"type": "page_id", "page_id": "../secret"}, None),
    ],
)
async def test_an_entry_is_followed_upwards(
    monkeypatch: pytest.MonkeyPatch, above: Any, holds: bool | None
) -> None:
    notion = FakeNotion(
        entry("middle", on_page("column")),
        entry("column", on_page("root")),
        entry("table", TOP, "database"),
        entry("odd", {"type": "unknown"}),
        entry("circle", on_page("circle")),
    )
    notion.entries["refused"] = ConnectorPermissionError("no")
    tree = Tree(notion.http(monkeypatch), "x", {"root"}, Parents())
    assert await tree.holds(entry("one", above)) is holds
    # What is above a chosen entry does not matter, and it is never read.
    assert await tree.holds(entry("root", None)) is True
    assert "/pages/root" not in notion.calls and not any("secret" in one for one in notion.calls)


async def test_an_outage_is_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion()
    notion.entries["one"] = ConnectorProviderUnavailableError("down")
    tree = Tree(notion.http(monkeypatch), "x", {"root"}, Parents())
    with pytest.raises(ConnectorProviderUnavailableError):
        await tree.holds(entry("two", on_page("one")))


# --- passes ---------------------------------------------------------------------------------------


async def _list(adapter: Any, credential: dict[str, Any]) -> tuple[list[str], int]:
    ids: list[str] = []
    cursor: dict[str, Any] = {}
    for calls in range(1, 20):
        page = await adapter.list_items(
            organization_id="11111111-2222-3333-4444-555555555555",
            connection_id="11111111-2222-3333-4444-555555555555",
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor=cursor,
            page_size=100,
        )
        ids += [item.provider_item_id for item in page.items]
        cursor = page.next_cursor or {}
        if "since" in cursor:
            return ids, calls
    raise AssertionError("no end")


async def test_a_pass_with_chosen_and_older_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(
        entry("root"),
        entry("below", on_page("root")),
        entry("old"),
        entry("belowold", on_page("old")),
        entry("table", TOP, "database"),
        entry("row", in_table("table")),
        entry("person", TOP, "user"),
        entry("trashed", on_page("root"), in_trash=True),
        entry("unclear", None),
    )
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)
    credential = {**CREDENTIAL, "page_ids": ["page:root", "old"], "database_ids": ["table"]}
    ids, _ = await _list(adapter, credential)
    # Rows come from the query of the database, which has none here.
    assert sorted(ids) == ["below", "old", "root", "table"]


async def test_a_search_goes_on_within_one_call(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(entry("root"))
    away = [[entry(f"away{number}")] for number in range(4)]
    notion.searches = [*away, [entry("below", on_page("root"))]]
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)
    ids, calls = await _list(adapter, {**CREDENTIAL, "page_ids": ["page:root"]})
    # The chosen page, three pages of the search, and the other two.
    assert (ids, calls) == (["root", "below"], 3)
    assert {body["page_size"] for body in notion.bodies} == {50}


async def test_what_is_missing_after_a_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(
        entry("below", on_page("root")),
        entry("moved"),
        entry("unclear", None),
        entry("trashed", on_page("root"), in_trash=True),
    )
    notion.entries["refused"] = ConnectorContentError("odd answer")
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)
    names = ["below", "moved", "unclear", "trashed", "refused", "lost"]
    gone = await adapter.find_gone(
        items=[MissingItem(name, "cloud_file") for name in names],
        provider_source_id=None,
        decrypted_credential={**CREDENTIAL, "page_ids": ["page:root"]},
    )
    assert gone == {"moved", "trashed", "lost"}


async def test_comments_of_missing_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(entry("below", on_page("root")), entry("moved"))
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)

    async def ask(**settings: Any) -> set[str]:
        items = [
            MissingItem("comment:1", "comment", "below"),
            MissingItem("comment:2", "comment", "below"),
            MissingItem("comment:3", "comment", "moved"),
            MissingItem("comment:4", "comment", None),
        ]
        found: set[str] = await adapter.find_gone(
            items=items,
            provider_source_id=None,
            decrypted_credential={**CREDENTIAL, "page_ids": ["page:root"], **settings},
        )
        return {one.removeprefix("comment:") for one in found}

    async def comments(**_: Any) -> list[dict[str, Any]]:
        return [{"id": "1"}]

    async def refused(**_: Any) -> list[dict[str, Any]]:
        raise ConnectorPermissionError("no")

    monkeypatch.setattr(adapter, "_all_results", comments)
    assert await ask(include_comments=True) == {"2", "3", "4"}
    assert await ask() == {"1", "2", "3", "4"}
    monkeypatch.setattr(adapter, "_all_results", refused)
    assert await ask(include_comments=True) == {"1", "2", "3", "4"}


async def test_an_older_choice_is_a_complete_list(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(entry("a"))
    gone = await notion.http(monkeypatch, NotionConnectorAdapter).find_gone(
        items=[MissingItem("a", "cloud_file")],
        provider_source_id=None,
        decrypted_credential={**CREDENTIAL, "page_ids": ["b"]},
    )
    assert gone == {"a"} and not notion.calls


async def test_blocks_at_the_depth_limit_are_not_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter()

    async def blocks(**_: Any) -> list[dict[str, Any]]:
        return [{"id": "1", "has_children": True}]

    monkeypatch.setattr(adapter, "_all_results", blocks)
    found = await adapter._collect_blocks_recursive(
        access_token="x", block_id="a", current_depth=2, max_depth=2
    )
    assert "_children" not in found[0]


# --- the list -------------------------------------------------------------------------------------


async def _sources(adapter: Any, **ask: Any) -> tuple[list[str], str | None]:
    found = await adapter.discover_sources(decrypted_credential=CREDENTIAL, **ask)
    return [one.provider_source_id for one in found.sources], found.next_cursor


async def test_the_list_shows_what_is_at_the_top(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(
        entry("a"),
        entry("b", TOP, "database", title=""),
        entry("c", on_page("a")),
        entry("d", on_page("a")),
        entry("e", on_page("hidden")),
        entry("f", {"type": "block_id", "block_id": "x"}),
        entry("g", None),
        entry("h", in_table("odd")),
        entry("i", in_trash=True),
        entry("j", TOP, "user"),
    )
    notion.entries["odd"] = ConnectorPermissionError("no")
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)
    found = await adapter.discover_sources(decrypted_credential=CREDENTIAL)
    assert [(one.provider_source_id, one.name) for one in found.sources] == [
        ("page:a", "A"),
        ("database:b", "Untitled"),
        ("page:e", "E"),
    ]
    assert notion.calls.count("/pages/a") == 1


async def test_a_page_without_a_title_has_a_name_in_the_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = FakeNotion(entry("a", title="")).http(monkeypatch, NotionConnectorAdapter)
    [source] = (await adapter.discover_sources(decrypted_credential=CREDENTIAL)).sources
    assert (source.name, source.url) == ("Untitled", None)


async def test_the_list_asks_for_few_parents(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(*(entry(f"p{n}", on_page(f"hidden{n}")) for n in range(15)))
    ids, _ = await _sources(notion.http(monkeypatch, NotionConnectorAdapter))
    assert len(ids) == 10


async def test_a_search_finds_entries_at_any_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    notion = FakeNotion(entry("a"))
    notion.searches = [[], [entry("c", on_page("a"))], *([[]] * 8)]
    adapter = notion.http(monkeypatch, NotionConnectorAdapter)
    assert await _sources(adapter, query="  my  page ", page_size=500) == (["page:c"], "2")
    assert notion.bodies[0] == {"page_size": 100, "query": "my page"}
    # Nothing found after some calls: the list goes on from there.
    assert await _sources(adapter, query="my page", cursor="2") == ([], "7")
