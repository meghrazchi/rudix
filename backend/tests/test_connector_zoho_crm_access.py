"""Zoho CRM connector: stored items follow the rights of today, not those of their last text."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from tests.test_connector_zoho_crm import IDS, Fake, error, fake, key_of

__all__ = ["fake"]


def of_module(name: str, answer: httpx.Response) -> object:
    return lambda request: answer if request.url.params.get("module") == name else None


async def test_a_refused_module_has_no_readers(fake: Fake) -> None:
    items, _ = await fake.full()
    deal, account = items[fake.service.first], items[fake.service.account]
    assert await fake.people_of(deal.access.readers) == {"1001", "1002", "1004"}
    fake.on("/Deals", error(403, "NO_PERMISSION"))
    assert await fake.people_of(deal.access.readers) == set()
    assert len(await fake.people_of(account.access.readers)) == 5
    # Nothing says that the records are gone.
    assert await fake.gone(fake.service.first) == set()


async def test_refused_fields_close_a_module(fake: Fake) -> None:
    items, _ = await fake.full()
    fake.on("/settings/fields", of_module("Deals", error(403, "NO_PERMISSION")))  # type: ignore[arg-type]
    assert await fake.people_of(items[fake.service.first].access.readers) == set()


async def test_all_modules_refused(fake: Fake) -> None:
    items, cursor = await fake.full()
    fake.on("/settings/fields", error(403, "NO_PERMISSION"))
    fake.forget()
    for call in (fake.adapter.list_items, fake.adapter.delta_sync):
        with pytest.raises(ConnectorPermissionError):
            await call(decrypted_credential=fake.credential, cursor=cursor, page_size=2, **IDS)
    for item in items.values():
        assert await fake.people_of(item.access.readers) == set()


async def test_an_unclear_answer_does_not_close_a_module(fake: Fake) -> None:
    items, _ = await fake.full()
    fake.on(
        "/Deals",
        lambda request: (
            error(400, "INVALID_DATA") if request.url.params.get("per_page") == "1" else None
        ),
    )
    assert "1002" in await fake.people_of(items[fake.service.first].access.readers)


async def test_a_field_that_is_hidden_later(fake: Fake) -> None:
    """The stored text still holds the amount, so the profile loses the text at once."""
    items, cursor = await fake.full()
    old = items[fake.service.first].access.readers
    fake.service.hidden_fields = {"Amount": {"502"}}
    assert await fake.people_of(old) == {"1001"}
    _, _, again = await fake.delta(cursor)
    assert again
    items, _ = await fake.full()
    assert await fake.people_of(items[fake.service.first].access.readers) == {
        "1001",
        "1002",
        "1004",
    }


async def test_notes_that_are_hidden_later(fake: Fake) -> None:
    items, _ = await fake.full()
    old = items[fake.service.account].access.readers
    fake.service.profiles["503"].discard("Notes")
    assert await fake.people_of(old) == {"1001", "1002", "1003", "1004"}


async def test_a_linked_module_that_becomes_private(fake: Fake) -> None:
    items, _ = await fake.full()
    old = items[fake.service.first].access.readers
    fake.service.sharing["Accounts"] = "private"
    assert await fake.people_of(old) == set()


async def test_another_organization_opens_nothing(fake: Fake) -> None:
    items, _ = await fake.full()
    fake.on("/org", httpx.Response(200, json={"org": [{"zgid": "77"}]}))
    for item in items.values():
        assert await fake.people_of(item.access.readers) == set()


async def test_a_new_owner_arrives_without_the_notes(fake: Fake) -> None:
    """Notes that Zoho refuses do not keep a record with its old readers."""
    _, cursor = await fake.full()
    service = fake.service
    fake.on(f"/Deals/{key_of(service.first)}/Notes", error(403, "NO_PERMISSION"))
    service._give(service.first, "1001")
    changes, _, _ = await fake.delta(cursor)
    item = changes[service.first].item
    assert item is not None and await fake.people_of(item.access.readers) == {"1001"}
    text = (await fake.download(service.first))[0].decode()
    assert "called on Monday" not in text


async def test_a_download_of_a_module_that_was_refused(fake: Fake) -> None:
    fake.on("/Deals", error(403, "NO_PERMISSION"))
    with pytest.raises(ConnectorContentError):
        await fake.download(fake.service.first)
