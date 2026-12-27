"""Contentful: which linked entries and assets are written into a document."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.domains.connectors.providers.contentful.client import ContentfulTooLargeError
from app.domains.connectors.providers.contentful.config import Settings, parse_settings
from app.domains.connectors.providers.contentful.links import by_ids, read_linked
from app.domains.connectors.providers.contentful.render import Source, Writer
from app.domains.connectors.providers.contentful.schema import ContentType, Schema
from tests.test_connector_contentful import ACCOUNT, CHOSEN, SOURCE, TYPES, entry, link


def chosen(depth: int = 1, **settings: Any) -> Settings:
    given = {"content_type_ids": sorted(CHOSEN), "link_depth": depth, **settings}
    return parse_settings(given)


# -- linked entries --------------------------------------------------------------------------


class Store:
    """``sys.id[in]`` queries over entries and assets."""

    def __init__(self, *rows: dict[str, Any], refuse: Callable[[list[str]], bool] | None = None):
        self.rows = {row["sys"]["id"]: row for row in rows}
        self.refuse = refuse
        self.asked: list[list[str]] = []

    async def get(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        ids = query["sys.id[in]"].split(",")
        self.asked.append(ids)
        if self.refuse and self.refuse(ids):
            raise ContentfulTooLargeError("too large")
        return {"items": [self.rows[key] for key in ids if key in self.rows]}


async def test_links_are_read_to_the_chosen_depth() -> None:
    parts = [entry(f"e{n}", "part", name=f"N{n}", next=link(f"e{n + 1}")) for n in range(1, 6)]
    store: Any = Store(*parts, {"sys": {"id": "f"}, "fields": {"title": "F"}})
    root = entry(
        "e0",
        "part",
        next=[link("e1"), link("e0"), link("bad,id"), link("f", "Asset"), link("gone")],
    )
    (nothing,) = await read_linked(store, [root], SOURCE, chosen(0))
    assert not nothing.entries and not store.asked
    (found,) = await read_linked(store, [root], SOURCE, chosen(2))
    assert set(found.entries) == {"e1", "e2", "e3"}
    assert set(found.assets) == {"f"}
    assert all("bad,id" not in asked for asked in store.asked)


async def test_links_per_document_are_bounded() -> None:
    many = [entry(f"m{n}", "part", name="x") for n in range(80)]
    store: Any = Store(*many)
    root = entry("r", "part", next=[link(f"m{n}") for n in range(80)])
    other = entry("s", "part", next=[link("m1"), link("m1")])
    first, second = await read_linked(store, [root, other], SOURCE, chosen())
    assert len(first.entries) == 50 and set(second.entries) == {"m1"}


async def test_an_entry_is_asked_for_once() -> None:
    parts = [entry("a", "part", name="A"), entry("b", "part", next=link("a"))]
    store: Any = Store(*parts)
    roots = [entry("r", "part", next=link("a")), entry("s", "part", next=link("b"))]
    _, second = await read_linked(store, roots, SOURCE, chosen())
    assert set(second.entries) == {"a", "b"}
    assert sorted(key for asked in store.asked for key in asked) == ["a", "b"]


async def test_a_refused_part_is_split() -> None:
    rows = [entry("a"), entry("b"), entry("c")]
    store: Any = Store(*rows, refuse=lambda ids: "b" in ids)
    assert set(await by_ids(store, "entries", ["a", "b", "c"], {})) == {"a", "c"}
    assert await by_ids(store, "entries", [], {}) == {}


async def test_a_type_that_was_not_chosen_gives_its_title_only() -> None:
    types = {**TYPES, "note": ContentType("note", "Note", "name", (("name", "Name"),))}
    source = Source(Schema(types, ("en-US",)), "")
    store: Any = Store(
        entry("n", "note", name="Internal", secret="salary list", next=link("under")),
        entry("untitled", "note", secret="hidden"),
        entry("lost", "removed_type", name="Unreadable"),
        entry("under", "part", name="Below the note"),
        entry("p", "part", name="Chosen", next=link("n")),
        {"sys": {"id": "f"}, "fields": {"title": "Plan", "description": "secret"}},
        {"sys": {"id": "g"}, "fields": {"file": {"fileName": "salaries.pdf"}}},
    )
    links = [link(key) for key in ("n", "untitled", "lost", "p")]
    root = entry("r", "page", title="Article", body=links, files=[link("f", "Asset")])
    root["fields"]["more"] = link("g", "Asset")
    (found,) = await read_linked(store, [root], source, chosen(3))
    assert "under" not in found.entries, "a link of an unchosen entry was followed"
    written = Writer(source, found).document(root)
    assert "Internal" in written and "Name: Chosen\nNext: Internal" in written
    for absent in ("salary", "salaries", "hidden", "Unreadable", "Below", "untitled", "secret"):
        assert absent not in written
    assert "[File: Plan]" in written
    (with_files,) = await read_linked(store, [root], source, chosen(include_assets=True))
    assert "[File: salaries.pdf]" in Writer(source, with_files).document(root)


def test_the_whole_choice_counts_for_links_and_cursors() -> None:
    both = {"content_type_ids": ["page", "part"]}
    one_source = parse_settings(both, source_id="page")
    assert one_source.content_types == ("page",) and one_source.linked_types == CHOSEN
    fewer = parse_settings({"content_type_ids": ["page"]}, source_id="page")
    assert one_source.fingerprint(ACCOUNT) != fewer.fingerprint(ACCOUNT)
    assert parse_settings({}, source_id="page").linked_types == frozenset()
