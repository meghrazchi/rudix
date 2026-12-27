"""DocuSign connector: full pass, changes, missing items, downloads."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.docusign.state import MAX_RECENT, SyncState
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    MissingItem,
)
from tests.test_connector_docusign_fake import (
    ACCOUNT,
    CONNECTION,
    ME,
    ORG,
    OTHER_ACCOUNT,
    FakeDocuSign,
    ago,
    call,
    credential,
    envelope,
    full_pass,
    guid,
    recipient,
)


def ids(*numbers: int) -> list[str]:
    return [item for n in numbers for item in (f"envelope:{guid(n)}", f"document:{guid(n)}:1")]


async def test_contract() -> None:
    await run_adapter_contract_suite(
        FakeDocuSign(envelope(1)).adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


async def test_full_pass_over_pages_gives_the_same_items_again() -> None:
    fake = FakeDocuSign(*(envelope(n) for n in range(1, 6)), envelope(6, status="sent"))
    adapter = fake.adapter()
    items, cursor = await full_pass(adapter, page_size=2)
    assert [item.provider_item_id for item in items] == ids(1, 2, 3, 4, 5)
    assert cursor["done"] is True and "Contract" not in json.dumps(cursor)
    assert [item.provider_parent_id for item in items[:2]] == [None, f"envelope:{guid(1)}"]
    assert str(items[0].organization_id) == ORG and str(items[0].connection_id) == CONNECTION
    assert fake.paths().count("userinfo") == 1
    again, _ = await full_pass(fake.adapter(), page_size=50)
    assert [i.content_hash for i in again] == [i.content_hash for i in items]


async def test_only_twenty_envelopes_are_asked_for_at_once() -> None:
    fake = FakeDocuSign(envelope(1))
    await full_pass(fake.adapter(), page_size=500)
    search = next(r for r in fake.requests if r.url.path.endswith("/envelopes"))
    assert search.url.params["count"] == "20"
    assert ACCOUNT in search.url.path


async def test_source_id_reaches_the_items() -> None:
    source = str(uuid4())
    page = (
        await FakeDocuSign(envelope(1))
        .adapter()
        .list_items(**{**call({}), "external_source_id": source})
    )
    assert {str(item.external_source_id) for item in page.items} == {source}


async def test_delta_reads_only_what_is_new() -> None:
    fake = FakeDocuSign(envelope(1), envelope(2, when=ago(minutes=2)))
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter)
    fake.envelopes.append(envelope(3, when=ago(minutes=1)))
    fake.requests.clear()
    page = await adapter.delta_sync(**call(cursor))
    assert [item.provider_item_id for item in page.items] == ids(3)
    # Envelope 2 is in the overlap, and is not polled again.
    assert fake.paths().count("recipients") == 1
    fake.requests.clear()
    quiet = await adapter.delta_sync(**call(page.next_cursor or {}))
    assert (quiet.items, quiet.has_more, fake.paths()) == ([], False, ["envelopes"])


async def test_delta_continues_over_pages() -> None:
    fake = FakeDocuSign()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter)
    fake.envelopes = [envelope(n, when=ago(minutes=9 - n)) for n in (1, 2, 3)]
    found: list[str] = []
    more = True
    while more:
        page = await adapter.delta_sync(**call(cursor, page_size=2))
        found += [item.provider_item_id for item in page.items]
        cursor, more = page.next_cursor or {}, page.has_more
    assert found == ids(1, 2, 3)


async def test_delta_removes_a_deleted_envelope() -> None:
    fake = FakeDocuSign(envelope(1), envelope(2))
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter)
    fake.envelopes = [
        envelope(1, status="deleted", when=ago(minutes=1)),
        envelope(2, status="deleted", when=ago(minutes=1), envelopeDocuments=None),
    ]
    page = await adapter.delta_sync(**call(cursor))
    assert all(item.is_deleted for item in page.items)
    assert [item.provider_item_id for item in page.items] == [*ids(1), f"envelope:{guid(2)}"]


@pytest.mark.parametrize("change", ["history", "account", "person"])
async def test_other_settings_ask_for_a_full_pass(change: str) -> None:
    fake = FakeDocuSign(envelope(1))
    _, cursor = await full_pass(fake.adapter())
    config: dict[str, Any] = {}
    if change == "history":
        config = {"history_months": 12}
    elif change == "account":
        config = {"account_id": OTHER_ACCOUNT.upper()}
    else:
        fake.user["sub"] = guid(5)
    page = await fake.adapter().delta_sync(**call(cursor, **config))
    assert page.full_pass_needed and not page.has_more and page.items == []
    # In a full pass the listing starts over.
    fresh = await fake.adapter().list_items(**call(cursor, **config))
    assert len(fresh.items) == 2


def test_remembered_envelopes_are_limited() -> None:
    state = SyncState("x", ago(minutes=0))
    state.recent = ["mark"] * MAX_RECENT
    state.note(envelope(1, when=ago(minutes=0)))
    assert len(state.recent) == MAX_RECENT


async def test_trashed_and_purged_envelopes_are_left_out() -> None:
    bin_, sent = {"type": "recyclebin"}, {"type": "sentitems"}
    fake = FakeDocuSign(
        envelope(1, folders=[bin_]),
        envelope(2, folders=[bin_, sent]),
        envelope(3, purgeState="documents_and_metadata_purged"),
        envelope(4, purgeState="documents_purged"),
        envelope(5, purgeState="documents_queued"),
    )
    items, _ = await full_pass(fake.adapter())
    assert [i.provider_item_id for i in items] == [*ids(2), f"envelope:{guid(4)}", *ids(5)]


async def test_a_page_asked_for_again_polls_no_envelope_twice() -> None:
    fake = FakeDocuSign(envelope(1), envelope(2))
    adapter = fake.adapter()
    answers = [httpx.Response(200, json={}), httpx.Response(503), httpx.Response(200, json={})]
    fake.replies["recipients"] = lambda request: answers.pop(0)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(adapter)
    items, _ = await full_pass(adapter)
    assert len(items) == 4
    asked = [r.url.path.split("/")[-2] for r in fake.requests if r.url.path.endswith("recipients")]
    assert asked == [guid(1), guid(2), guid(2)]


async def test_an_envelope_that_vanished_while_listing_is_left_out() -> None:
    fake = FakeDocuSign(envelope(1))
    fake.replies["recipients"] = httpx.Response(404)
    items, _ = await full_pass(fake.adapter())
    assert items == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"totalSetSize": "2"},
        {"totalSetSize": "2", "envelopes": ["x"]},
        {"totalSetSize": "2", "envelopes": [envelope(1)]},
        {"totalSetSize": "2", "envelopes": [], "nextUri": "/next"},
        {"totalSetSize": "1", "envelopes": [{"envelopeId": "../users", "status": "completed"}]},
        {"totalSetSize": "1", "envelopes": [{"status": "completed"}]},
        {"totalSetSize": "1", "envelopes": [{"envelopeId": guid(1)}]},
    ],
)
async def test_an_incomplete_page_never_ends_the_list(body: dict[str, Any]) -> None:
    fake = FakeDocuSign()
    fake.replies["envelopes"] = httpx.Response(200, json=body)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter())


# -- missing items ---------------------------------------------------------------------------


async def gone(fake: FakeDocuSign, *item_ids: str) -> set[str]:
    return await fake.adapter().find_gone(
        items=[MissingItem(item_id, "record") for item_id in item_ids],
        provider_source_id=None,
        decrypted_credential=credential(),
    )


async def test_only_envelopes_that_are_really_gone_are_removed() -> None:
    fake = FakeDocuSign(
        envelope(1),
        envelope(2, status="voided"),
        envelope(3, when=ago(days=4000)),
        envelope(4),
        envelope(5, folders=[]),
        envelope(6, envelopeDocuments=None),
        envelope(7, completedDateTime=None),
    )
    fake.hidden = {guid(4), guid(5)}
    found = await gone(fake, *ids(1, 2, 3, 4, 5, 6, 7, 8), f"document:{guid(1)}:9")
    assert found == {*ids(2, 3, 5, 8), f"document:{guid(1)}:9"}


async def test_an_unclear_answer_keeps_the_item_and_no_access_removes_it() -> None:
    fake = FakeDocuSign()
    fake.replies = {guid(1): httpx.Response(400), guid(2): httpx.Response(403)}
    assert await gone(fake, *ids(1, 2)) == set(ids(2))


async def test_unknown_ids_ask_nothing() -> None:
    fake = FakeDocuSign()
    assert await gone(fake, "something:else") == set()
    assert fake.requests == []


# -- downloads --------------------------------------------------------------------------------


async def download(adapter: Any, item_id: str) -> Any:
    return await adapter.download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=credential()
    )


async def test_the_record_has_subject_dates_and_parties() -> None:
    fake = FakeDocuSign(envelope(1))
    fake.recipients[guid(1)] = {
        "signers": [recipient(2, routingOrder="2"), recipient(1), "odd"],
        "inPersonSigners": [{"signerName": "Walk In", "routingOrder": None}],
        "carbonCopies": [{"routingOrder": "3"}],
        "currentRoutingOrder": "3",
    }
    adapter = fake.adapter()
    items, _ = await full_pass(adapter)
    calls = len(fake.requests)
    content, name, mime = await download(adapter, items[0].provider_item_id)
    assert len(fake.requests) == calls, "the text of a listed envelope is remembered"
    text = content.decode()
    assert text.startswith(
        "Contract 1\n\nStatus: Completed\nSender: Me\nSent: 2026-01-02 03:04 UTC"
    )
    assert text.endswith(
        "Parties:\n- Walk In (in-person signer)\n- Person 1 (signer)\n"
        "- Person 2 (signer)\n- Unnamed (copy)\n"
    )
    assert "@" not in text
    assert (name, mime) == ("envelope.txt", "text/plain")
    # Another worker has no memory and gives the same bytes.
    assert (await download(fake.adapter(), items[0].provider_item_id))[0] == content


async def test_bare_envelopes_get_a_name() -> None:
    bare = envelope(
        1,
        emailSubject=" ",
        sender=None,
        sentDateTime=None,
        completedDateTime="2026-01-02T03:04:05",
        envelopeDocuments=[{"documentId": "1"}, "odd", {"documentId": "../x"}],
    )
    items, _ = await full_pass(FakeDocuSign(bare).adapter())
    assert [item.title for item in items] == ["Envelope aaaaaaaa", "Document 1"]
    assert items[0].updated_at.isoformat() == "2026-01-02T03:04:05+00:00"


async def test_document_download() -> None:
    fake = FakeDocuSign()
    content, name, mime = await download(fake.adapter(), f"document:{guid(1)}:1")
    assert (content, name, mime) == (b"%PDF-1.7 text", "document.pdf", "application/pdf")
    assert await download(fake.adapter(), f"document:{guid(1)}:../recipients") is None


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (httpx.Response(403), ConnectorContentError),
        (httpx.Response(404), ConnectorContentError),
        (httpx.Response(200, content=b"PK.."), ConnectorContentError),
        (httpx.Response(200, html="<html>"), ConnectorProviderUnavailableError),
    ],
)
async def test_unreadable_document(reply: httpx.Response, error: type[Exception]) -> None:
    fake = FakeDocuSign()
    fake.replies["1"] = reply
    with pytest.raises(error):
        await download(fake.adapter(), f"document:{guid(1)}:1")


async def test_text_of_an_envelope_that_is_gone() -> None:
    fake = FakeDocuSign(envelope(1, status="voided"))
    with pytest.raises(ConnectorContentError):
        await download(fake.adapter(), f"envelope:{guid(1)}")
    fake.replies["userinfo"] = httpx.Response(403)
    with pytest.raises(ConnectorPermissionError):
        await download(fake.adapter(), f"envelope:{guid(1)}")


async def test_connections_do_not_share_what_is_remembered() -> None:
    fake = FakeDocuSign(envelope(1))
    adapter = fake.adapter()
    items, _ = await full_pass(adapter)
    before = len(fake.requests)
    other = {**credential(), "connection_scope": "other-org:other"}
    await adapter.download_file_content(
        provider_item_id=items[0].provider_item_id, mime_type=None, decrypted_credential=other
    )
    assert "userinfo" in fake.paths()[before:]
    assert ME not in str(items[0].metadata)
