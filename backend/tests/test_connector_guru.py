"""Guru connector: what is listed, what is removed, and how calls fail."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.guru import adapter as adapter_module
from app.domains.connectors.providers.guru import client as client_module
from app.domains.connectors.providers.guru.adapter import GuruConnectorAdapter
from app.domains.connectors.providers.guru.config import parse_settings
from app.domains.connectors.providers.guru.normalizer import (
    card_text,
    card_url,
    html_to_text,
    timestamp,
)
from app.domains.connectors.providers.guru.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.guru.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    MissingItem,
)
from app.domains.connectors.services.sync.errors import is_temporary
from tests.test_connector_guru_support import (
    CONNECTION,
    ORG,
    Answer,
    Fake,
    card,
    credential,
    delta,
    full,
    run,
)


async def test_contract_and_registration() -> None:
    fake = Fake(card("a"))
    await run_adapter_contract_suite(
        fake.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )
    assert PROVIDER_KEY == REGISTRATION.key == "guru"
    assert isinstance(ADAPTER, GuruConnectorAdapter)


async def test_full_pass_over_pages_keeps_only_chosen_published_cards() -> None:
    fake = Fake(
        card("a", tags=[{"value": "zeta"}, {"value": "alpha"}, {}]),
        card("other", collection={"id": "c2"}),
        card("old", archived=True),
        card("b", verificationState="NEEDS_VERIFICATION"),
    )
    fake.page = 1
    items, cursor = await full(fake)
    assert set(items) == {"a", "b"}
    assert cursor == {"phase": "done", "known": ["a", "b"]}
    assert items["a"].source_url == "https://app.getguru.com/card/Ta/title"
    assert items["a"].provider_parent_id == "c1"
    verified, _ = await full(fake, credential(verified_only=True))
    assert set(verified) == {"a"}


async def test_unchanged_cards_keep_their_hash_and_edits_do_not() -> None:
    fake = Fake(card("a"), card("b"))
    first, cursor = await full(fake)
    changes, cursor, _ = await delta(fake, cursor)
    assert {c.item.content_hash for c in changes} == {i.content_hash for i in first.values()}
    fake.cards["a"]["content"] = "<p>new</p>"
    changes, cursor, needs_full = await delta(fake, cursor)
    hashes = {c.provider_item_id: c.item.content_hash for c in changes}
    assert hashes["a"] != first["a"].content_hash and hashes["b"] == first["b"].content_hash
    assert not needs_full


async def test_delta_removes_only_cards_that_are_really_gone() -> None:
    fake = Fake(card("a"), card("deleted"), card("hidden"), card("lagging"))
    _, cursor = await full(fake)
    del fake.cards["deleted"]
    fake.listed = ["a"]
    fake.fail["/cards/hidden/extended"] = lambda: Answer(403)
    changes, cursor, _ = await delta(fake, cursor)
    assert {c.provider_item_id for c in changes if c.is_deleted} == {"deleted", "hidden"}
    assert cursor["known"] == ["a", "lagging"]


async def test_too_large_card_is_not_taken_as_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 2_000)
    fake = Fake(card("a"))
    fake.fail["/cards/a/extended"] = lambda: Answer(200, content=b"x" * 3_000)
    missing = [MissingItem("a", "wiki_page"), MissingItem("../x", "wiki_page")]
    gone = await fake.adapter().find_gone(
        items=missing, provider_source_id=None, decrypted_credential=credential()
    )
    assert gone == {"../x"}


async def test_delta_that_misses_very_much_asks_for_a_full_pass() -> None:
    fake = Fake(*(card(f"k{n}") for n in range(30)))
    _, cursor = await full(fake)
    fake.listed = []
    changes, _, needs_full = await delta(fake, cursor)
    assert needs_full and not changes


async def test_many_removals_are_checked_in_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter_module, "MAX_CHECKS", 2)
    fake = Fake(*(card(f"k{n}") for n in range(10)))
    _, cursor = await full(fake)
    for name in ("k1", "k2", "k3"):
        del fake.cards[name]
    changes, cursor, _ = await delta(fake, cursor)
    assert sorted(c.provider_item_id for c in changes if c.is_deleted) == ["k1", "k2", "k3"]
    assert len(cursor["known"]) == 7


async def test_a_collection_that_vanishes_ends_the_run() -> None:
    fake = Fake(card("a"))
    _, cursor = await full(fake)
    fake.collections = []
    for method in ("list_items", "delta_sync"):
        with pytest.raises(ConnectorPermissionError):
            await run(fake.adapter(), method, {} if method == "list_items" else cursor)
    with pytest.raises(ConnectorPermissionError):
        await fake.adapter().find_gone(
            items=[], provider_source_id=None, decrypted_credential=credential()
        )


async def test_one_deleted_collection_does_not_stop_the_others() -> None:
    both = credential(collections=["c1", "c2"])
    fake = Fake(card("a"), card("sold", collection={"id": "c2"}), card("late"))
    _, cursor = await full(fake, both)
    fake.collections = fake.collections[:1]
    del fake.cards["sold"]
    fake.cards["a"]["content"] = "<p>new</p>"
    # Not listed this time, but there: it stays.
    fake.listed = ["a"]

    changes, following, needs_full = await delta(fake, cursor, both)
    items, _ = await full(fake, both)
    gone = await fake.adapter().find_gone(
        items=[MissingItem(name, "wiki_page") for name in ("sold", "late")],
        provider_source_id=None,
        decrypted_credential=both,
    )

    assert {c.provider_item_id for c in changes if c.is_deleted} == {"sold"} and not needs_full
    assert following["known"] == ["a", "late"]
    assert set(items) == {"a"} and gone == {"sold"}


@pytest.mark.parametrize("status", [400, 410, 422])
async def test_one_card_that_guru_refuses_does_not_stop_the_others(status: int) -> None:
    fake = Fake(card("a", shareStatus="PRIVATE"), card("b", boards=None), card("c"))
    for path in ("/cards/a/extended", "/cards/b/folders"):
        fake.fail[path] = lambda: Answer(status)
    items, _ = await full(fake)
    assert set(items) == {"a", "b", "c"}
    assert items["a"].access == ItemAccess.unknown()
    gone = await fake.adapter().find_gone(
        items=[MissingItem("a", "wiki_page")],
        provider_source_id=None,
        decrypted_credential=credential(),
    )
    # Only "not there" says that a card is gone.
    assert gone == ({"a"} if status == 410 else set())
    fake.fail["/search/cardmgr"] = lambda: Answer(status)
    with pytest.raises(ConnectorContentError):
        await full(fake)


async def test_empty_pages_go_on_within_one_call_and_then_hand_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter_module, "MAX_REQUESTS", 2)
    others = [card(f"o{n}", collection={"id": "c2"}) for n in range(3)]
    fake = Fake(*others, card("a"))
    fake.page = 1
    page = await run(fake.adapter(), "list_items", {})
    assert page.items == [] and page.has_more and page.next_cursor["token"] == "2"
    items, _ = await full(fake)
    assert set(items) == {"a"}


async def test_download_of_a_card_that_left() -> None:
    fake = Fake(card("a", archived=True), card("b"), card("c"))
    adapter = fake.adapter()

    async def get(card_id: str, **settings: Any) -> Any:
        return await adapter.download_file_content(
            provider_item_id=card_id, mime_type=None, decrypted_credential=credential(**settings)
        )

    assert await get("a") is None
    assert await get("../x") is None
    assert await get("b", collections=["c2"]) is None
    fake.fail["/cards/c/extended"] = lambda: Answer(403)
    for card_id in ("c", "missing"):
        with pytest.raises(ConnectorContentError):
            await get(card_id)
    fake.fail["/cards/c/extended"] = lambda: Answer(200, json=card("other"))
    with pytest.raises(ConnectorProviderUnavailableError):
        await get("c")


async def test_discover_sources() -> None:
    fake = Fake()
    fake.collections += [{"id": "bad id"}, {"id": "c3"}]
    every = await fake.adapter().discover_sources(decrypted_credential=credential())
    assert [s.provider_source_id for s in every.sources] == ["c1", "c2", "c3"]
    some = await fake.adapter().discover_sources(decrypted_credential=credential(), query="SAL")
    assert [s.name for s in some.sources] == ["Sales"]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (lambda: Answer(401), ConnectorAuthError),
        (lambda: Answer(403), ConnectorPermissionError),
        (lambda: Answer(429, headers={"retry-after": "7"}), ConnectorRateLimitError),
        (lambda: Answer(500), ConnectorProviderUnavailableError),
        (lambda: Answer(302, headers={"location": "https://x.test"}), None),
        (lambda: Answer(200, content=b"<html>"), None),
        (lambda: Answer(200, json={}), None),
        (lambda: Answer(200, json=["x"]), None),
        (lambda: Answer(200, json=[{"name": "no id"}]), None),
        (
            lambda: Answer(
                200, json=[], headers={"link": '<https://evil.test/a?token=1>; rel="next-page"'}
            ),
            None,
        ),
        (
            lambda: Answer(
                200,
                json=[],
                headers={"link": '<http://api.getguru.com/a?token=1>; rel="next-page"'},
            ),
            None,
        ),
        (
            lambda: Answer(
                200, json=[], headers={"link": '<https://api.getguru.com/a>; rel="next-page"'}
            ),
            None,
        ),
        (
            lambda: Answer(
                200,
                json=[],
                headers={"link": '<https://api.getguru.com:port/a?token=1>; rel="next-page"'},
            ),
            None,
        ),
    ],
)
async def test_bad_answers(answer: Callable[[], Answer], error: type[Exception] | None) -> None:
    fake = Fake(card("a"))
    fake.fail["/search/cardmgr"] = answer
    with pytest.raises(error or ConnectorProviderUnavailableError):
        await run(fake.adapter(), "list_items", {})


async def test_network_failure_and_paging_that_stands_still(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse() -> Answer:
        raise httpx.ConnectError("no")

    fake = Fake(card("a"))
    fake.fail["/search/cardmgr"] = refuse
    with pytest.raises(ConnectorProviderUnavailableError):
        await run(fake.adapter(), "list_items", {})

    def same(token: str) -> Callable[[], Answer]:
        link = f'<https://api.getguru.com/api/v1/x?token={token}>; rel="next-page"'
        return lambda: Answer(200, json=[], headers={"link": link})

    fake.fail = {"/search/cardmgr": same("7")}
    with pytest.raises(ConnectorProviderUnavailableError):
        await run(fake.adapter(), "list_items", {"phase": "cards", "token": "7", "known": []})
    fake.fail = {"/collections": same("7")}
    with pytest.raises(ConnectorProviderUnavailableError):
        await run(fake.adapter(), "list_items", {})


async def test_too_many_cards_is_a_lasting_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake(card("a"), card("b"), card("c"))
    _, cursor = await full(fake)
    monkeypatch.setattr(adapter_module, "MAX_IDS", 3)
    fake.cards["d"] = card("d")
    # "a" is gone as well; the run ends before it removes anything.
    del fake.cards["a"]
    fake.cards["e"] = card("e")
    for method, start in (("list_items", {}), ("delta_sync", cursor)):
        with pytest.raises(ConnectorContentError, match="hold more than 3 cards") as caught:
            await run(fake.adapter(), method, start)
        assert not is_temporary(caught.value)


async def test_list_that_follows_its_pages() -> None:
    fake = Fake(card("a"))
    link = '<https://api.getguru.com/api/v1/collections?token=2>; rel="next-page"'
    answers = iter(
        [Answer(200, json=[], headers={"link": link}), Answer(200, json=fake.collections)]
    )
    fake.fail["/collections"] = lambda: next(answers)
    page = await run(fake.adapter(), "list_items", {})
    assert [item.provider_item_id for item in page.items] == ["a"]


@pytest.mark.parametrize(
    "settings",
    [
        {"collections": []},
        {"collections": "c1"},
        {"collections": ["../c"]},
        {"collections": [f"c{n}" for n in range(101)]},
        {"verified_only": "yes"},
    ],
)
def test_bad_settings(settings: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(credential(**settings), None)


def test_settings_of_one_source_and_bad_keys() -> None:
    assert parse_settings(credential(), "c2").collections == {"c2"}
    for given in (None, {"email": "no", "user_token": "x"}):
        with pytest.raises(ConnectorAuthError):
            parse_settings({**credential(), "service_account_json": given}, None)
    assert "placeholder-token" not in repr(parse_settings(credential(), None))


def test_text_and_addresses() -> None:
    markdown = (
        '<div data-ghq-card-content-markdown-content="%2A%2Abold%2A%2A">'
        "<p>shown<br/></p></div><p>after</p><style>x</style><table><tr><td>cell</td></tr></table>"
    )
    text = html_to_text(markdown)
    assert "**bold**" in text and "shown" not in text and "after" in text and "cell" in text
    assert "x" not in text.split()
    assert html_to_text('<br data-ghq-card-content-markdown-content="a">b') == "a\nb"
    assert timestamp("2026-01-02T03:04:05").tzinfo is not None
    assert timestamp(None).year == 1970
    assert card_url(card("a", slug="../x")) == "https://app.getguru.com/card/a"
    assert card_text(card("a", preferredPhrase=" ", content=None), []).startswith("Card a")
    assert card_text(card("a", content="y" * 1_000_100), []).endswith("[truncated]\n")


async def test_records_that_are_not_records_and_lists_that_never_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake(card("a"))
    fake.fail["/cards/a/extended"] = lambda: Answer(200, json=[])
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter().download_file_content(
            provider_item_id="a", mime_type=None, decrypted_credential=credential()
        )
    monkeypatch.setattr(client_module, "MAX_LIST_PAGES", 2)
    answers = iter(range(1, 9))
    fake.fail = {
        "/collections": lambda: Answer(
            200,
            json=[],
            headers={"link": f'<https://api.getguru.com/c?token={next(answers)}>; rel="next-page"'},
        )
    }
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter().discover_sources(decrypted_credential=credential())


async def test_delta_over_several_pages() -> None:
    fake = Fake(card("a"), card("b"))
    _, cursor = await full(fake)
    fake.page = 1
    changes, cursor, _ = await delta(fake, cursor)
    assert [c.provider_item_id for c in changes] == ["a", "b"]
    assert cursor["known"] == ["a", "b"]
