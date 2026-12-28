"""Slack connector: full and change runs, restarts, and the sync engine, against a fake Slack."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from app.domains.connectors.providers.slack.adapter import SlackConnectorAdapter
from app.domains.connectors.providers.slack.config import SlackSetupError
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.models.connector import ExternalItem
from app.models.enums import ExternalItemType
from tests.connector_sync_support import (
    SqliteDb,
    count,
    item_counts,
    load_job_row,
    load_run_row,
    make_engine,
    outbox_rows,
    queue_run,
    seed_tenant,
    sqlite_factory,
)
from tests.test_connector_slack_fake import (
    CONNECTION,
    DAY,
    NOW,
    ORG,
    THREAD,
    arguments,
    at,
    credential,
    delta,
    full,
    make_adapter,
    message,
    reply,
    shared_file,
    text_of,
    workspace,
)


async def test_full_pass_makes_one_document_per_thread_and_day() -> None:
    slack = workspace()
    adapter = make_adapter(slack)
    items, _ = await full(adapter)

    assert set(items) == {THREAD, DAY, "day:C01:2026-05-06"}
    thread = items[THREAD]
    assert thread.item_type is ExternalItemType.thread
    assert thread.title == "#general: How do we deploy (https://x.test), @Bob?"
    assert thread.source_url == f"https://acme.slack.com/archives/C01/p{at(2).replace('.', '')}"
    assert thread.access == ItemAccess.restricted([AccessPrincipal.group("C01")])
    assert thread.metadata["message_count"] == 2
    text = await text_of(adapter, THREAD)
    assert "Ann (2026-06-13 12:00 UTC):\nHow do we deploy (https://x.test), @Bob?" in text
    assert "Bob (2026-06-13 14:24 UTC):\nRun the script & wait" in text
    assert "bot" not in text
    assert "too old" not in str(items)


async def test_download_reads_again_when_the_text_is_no_longer_in_memory() -> None:
    slack = workspace()
    adapter = make_adapter(slack)
    items, _ = await full(adapter)
    slack.page_cap = 1
    for item_id in items:
        # Another worker, without what the first one remembers.
        text = await text_of(make_adapter(slack), item_id)
        assert hash_text(text) == items[item_id].content_hash


async def test_small_pages_and_restarts_give_the_same_documents() -> None:
    slack = workspace()
    parent = at(3)
    slack.posts["C01"].append(message(parent, "Long thread"))
    slack.posts["C01"] += [reply(parent, at(2.9, n), f"reply {n}") for n in range(1, 40)]
    slack.posts["C01"] += [message(at(5, n), f"busy day {n}") for n in range(1, 40)]
    expected, _ = await full(make_adapter(slack))

    slack.page_cap = 15
    limited, _ = await full(make_adapter(slack))
    assert {k: v.content_hash for k, v in limited.items()} == {
        k: v.content_hash for k, v in expected.items()
    }

    # One call per page, and every fifth page is taken over by a new worker.
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    adapter = make_adapter(slack)
    with patch("app.domains.connectors.providers.slack.walk.MAX_STEPS", 1):
        for number in range(200):
            if number % 5 == 4:
                adapter = make_adapter(slack)
            page = await adapter.list_items(**arguments(cursor))
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                break
            cursor = page.next_cursor or {}
            assert "busy day" not in json.dumps(cursor)
            assert "reply" not in json.dumps(cursor).replace("replies", "")
    assert {k: v.content_hash for k, v in items.items()} == {
        k: v.content_hash for k, v in expected.items()
    }


@pytest.mark.parametrize("method", ["conversations.history", "conversations.replies"])
async def test_rate_limit_after_every_call_still_makes_progress(method: str) -> None:
    slack = workspace()
    slack.page_cap = 2
    slack.posts["C01"] += [message(at(1.6, n), f"busy {n}") for n in range(1, 9)]
    slack.posts["C01"] += [reply(at(2), at(1.9, n), f"reply {n}") for n in range(1, 9)]
    expected, _ = await full(make_adapter(slack))
    limited = httpx.Response(429, headers={"Retry-After": "60"})
    slack.script[method] = [limited, limited, None] * 100
    adapter = make_adapter(slack)
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    waits = 0
    for _ in range(100):
        try:
            page = await adapter.list_items(**arguments(cursor))
        except ConnectorRateLimitError as exc:
            assert exc.retry_after_seconds == 60
            waits += 1
            continue
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert waits > 2
    assert {k: v.content_hash for k, v in items.items()} == {
        k: v.content_hash for k, v in expected.items()
    }


async def test_much_missing_asks_for_a_full_pass() -> None:
    slack = workspace()
    for number in range(1, 31):
        parent = at(3, number)
        slack.posts["C01"] += [message(parent, "Thread"), reply(parent, at(2, number), "Yes")]
    adapter = make_adapter(slack)
    _, cursor = await full(adapter)
    slack.posts["C01"] = []
    removed: list[Any] = []
    while True:
        page = await adapter.delta_sync(**arguments(cursor))
        removed += page.items
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert removed == [] and page.full_pass_needed


async def test_change_run_finds_new_edited_deleted_and_nothing_else() -> None:
    slack = workspace()
    slack.posts["C01"].append(message(at(4), "Lonely"))
    slack.posts["C01"].append(message(at(5), "Will get a reply"))
    slack.posts["C01"].append(message(at(6), "Thread to delete"))
    slack.posts["C01"].append(reply(at(6), at(5.9), "yes"))
    slack.posts["C01"].append(message(at(20), "Old thread"))
    slack.posts["C01"].append(reply(at(20), at(3), "Also for all", subtype="thread_broadcast"))
    adapter = make_adapter(slack)
    before, cursor = await full(adapter)
    assert "Also for all" in await text_of(adapter, f"thread:C01:{at(20)}")
    assert "day:C01:2026-06-12" not in before  # A reply shown in the channel stays a reply.

    same, deleted, cursor = await delta(adapter, cursor)
    assert all(before[key].content_hash == item.content_hash for key, item in same.items())
    assert not deleted & set(before)
    assert "day:C01:2026-05-06" not in same  # Older than the days that are read again.

    posts = slack.posts["C01"]
    next(p for p in posts if p["text"] == "First loose").update(
        text="First, edited", edited={"user": "U1", "ts": at(0.5)}
    )
    posts.append(reply(at(2), at(0.1), "One more thing"))
    posts.append(reply(at(5), at(0.1, 1), "Here it is"))
    slack.posts["C01"] = [
        p for p in posts if p["text"] != "Lonely" and at(6) not in (p["ts"], p.get("thread_ts"))
    ]
    changed, deleted, cursor = await delta(adapter, cursor)
    assert changed[THREAD].content_hash != before[THREAD].content_hash
    assert changed[DAY].content_hash != before[DAY].content_hash
    assert changed[DAY].updated_at == NOW - timedelta(days=0.5)
    assert f"thread:C01:{at(5)}" in changed
    assert {"day:C01:2026-06-11", "day:C01:2026-06-10", f"thread:C01:{at(6)}"} <= deleted

    # All replies go: the thread becomes a message of its day again.
    slack.posts["C01"] = [p for p in slack.posts["C01"] if p.get("thread_ts") != at(5)]
    changed, deleted, _ = await delta(adapter, cursor)
    assert f"thread:C01:{at(5)}" in deleted
    assert "day:C01:2026-06-10" in changed


async def test_change_run_continues_after_a_restart() -> None:
    slack = workspace()
    _, cursor = await full(make_adapter(slack))
    slack.page_cap = 1
    with patch("app.domains.connectors.providers.slack.walk.MAX_STEPS", 1):
        page = await make_adapter(slack).delta_sync(**arguments(cursor))
        assert page.has_more
        items, _, done = await delta(make_adapter(slack), page.next_cursor or {})
    assert {THREAD, DAY} <= set(items)
    assert done["mode"] == "done"
    # A cursor of a run that had read everything ends the run without another call.
    finished = {**(page.next_cursor or {}), "todo": [], "ch": None}
    last = await make_adapter(slack).delta_sync(**arguments(finished))
    assert (last.items, last.has_more) == ([], False)


async def test_newly_chosen_channel_is_read_from_the_start_of_the_history() -> None:
    slack = workspace()
    slack.channel("C02", "sales")
    slack.posts["C02"] = [message(at(100), "Old deal")]
    adapter = make_adapter(slack)
    _, cursor = await full(adapter)
    both = credential(channel_ids=["C01", "C02"])
    items, _, cursor = await delta(adapter, cursor, both)
    assert "day:C02:2026-03-07" in items
    items, _, _ = await delta(adapter, cursor, both)
    assert "day:C02:2026-03-07" not in items


async def test_unusable_cursor_asks_for_a_full_pass() -> None:
    slack = workspace()
    for cursor in ({"token": "x"}, {"v": 1, "started_at": at(1), "seen": None}):
        page = await make_adapter(slack).delta_sync(**arguments(cursor))
        assert (page.full_pass_needed, page.items, page.has_more) == (True, [], False)
    assert slack.calls == []


async def test_history_setting_limits_the_start() -> None:
    items, _ = await full(make_adapter(workspace()), credential(history_months=1))
    assert "day:C01:2026-05-06" not in items


async def test_files_are_items_and_follow_their_message() -> None:
    slack = workspace()
    slack.files["F01"] = shared_file()
    slack.posts["C01"].append(message(at(1), "", files=[slack.files["F01"], {"id": 3}, "x"]))
    slack.posts["C01"].append(message(at(1.1), "listing", files="broken"))
    slack.posts["C01"].append(reply(at(2), at(1.2), "see", files=[shared_file("F02")]))
    adapter = make_adapter(slack)
    items, cursor = await full(adapter)
    assert {"file:C01:F01", "file:C01:F02"} <= set(items)
    item = items["file:C01:F01"]
    assert (item.item_type, item.title) == (ExternalItemType.attachment, "plan.pdf")
    assert item.access == ItemAccess.restricted([AccessPrincipal.group("C01")])
    loaded = await adapter.download_file_content(
        provider_item_id="file:C01:F01", mime_type=None, decrypted_credential=credential()
    )
    assert loaded == (b"%PDF-1.4\n", "plan.pdf", "application/pdf")

    slack.posts["C01"] = [p for p in slack.posts["C01"] if p["ts"] != at(1)]
    _, deleted, _ = await delta(adapter, cursor)
    assert "file:C01:F01" in deleted
    assert "file:C01:F02" not in deleted


async def test_thread_deleted_between_two_calls_is_left_out() -> None:
    slack = workspace()
    slack.script["conversations.replies"] = [{"ok": False, "error": "thread_not_found"}]
    items, _ = await full(make_adapter(slack))
    assert THREAD not in items
    assert DAY in items
    slack.script["conversations.replies"] = [{"ok": False, "error": "file_not_found"}]
    with pytest.raises(Exception, match="file_not_found"):
        await full(make_adapter(slack))


async def test_channel_that_turned_private_or_disappeared_closes() -> None:
    slack = workspace()
    slack.channel("C02", "sales")
    slack.posts["C02"] = [message(at(1), "Deal")]
    cred = credential(channel_ids=["C01", "C02"])
    adapter = make_adapter(slack)
    _, cursor = await full(adapter, cred)
    slack.channels["C01"]["is_private"] = True
    page = await adapter.delta_sync(**arguments(cursor, cred))
    changes = {change.provider_item_id: change for change in page.items}
    assert changes[THREAD].is_deleted
    assert {key for key, change in changes.items() if change.item} == {"day:C02:2026-06-14"}
    assert page.full_pass_needed  # Older documents of the channel have to go as well.
    page = await adapter.delta_sync(**arguments(page.next_cursor or {}, cred))
    assert not page.full_pass_needed

    for gone in ({"is_member": False}, {"is_im": True}, None):
        slack.channel("C01")
        if gone is None:
            del slack.channels["C01"]
        else:
            slack.channels["C01"].update(gone)
        items, _ = await full(adapter, cred)
        assert set(items) == {"day:C02:2026-06-14"}
    assert (await full(adapter))[0] == {}  # Ends well, so that the documents are removed.


async def test_private_channel_needs_the_option_and_the_scope() -> None:
    slack = workspace()
    slack.channels["C01"]["is_private"] = True
    assert (await full(make_adapter(slack)))[0] == {}
    private = credential(include_private_channels=True)
    items, _ = await full(make_adapter(slack), private)
    assert items[THREAD].metadata["channel_type"] == "private"
    slack.script["conversations.info"] = [{"ok": False, "error": "missing_scope"}]
    assert (await full(make_adapter(slack), private))[0] == {}
    slack.script["conversations.info"] = [{"ok": False, "error": "access_denied"}]
    with pytest.raises(ConnectorPermissionError, match="access_denied"):
        await full(make_adapter(slack), private)


async def test_missing_or_invalid_choice_fails_and_never_syncs_everything() -> None:
    slack = workspace()
    adapter = make_adapter(slack)
    with pytest.raises(SlackSetupError, match="at least one"):
        await full(adapter, credential(channel_ids=[]))
    with pytest.raises(SlackSetupError, match="not valid"):
        await full(adapter, credential(channel_ids=["D01ABC"]))
    assert slack.calls == []


async def test_connections_with_the_same_token_share_no_text() -> None:
    slack = workspace()
    adapter = make_adapter(slack)
    await full(adapter)
    theirs = credential(connection_scope="another-organization:another-connection")
    slack.posts["C01"] = [message(at(2), "Theirs"), reply(at(2), at(1.9), "Only theirs")]
    calls = len(slack.calls)
    assert "Only theirs" in await text_of(adapter, THREAD, theirs)
    assert len(slack.calls) > calls
    assert "Run the script" in await text_of(adapter, THREAD)  # Ours is still in memory.
    with pytest.raises(ValueError, match="which connection"):
        await full(adapter, credential(connection_scope=None))


@pytest.mark.parametrize(
    ("item_id", "method"),
    [(THREAD, "conversations.replies"), (DAY, "conversations.history")],
)
async def test_reading_again_goes_on_after_a_rate_limit(item_id: str, method: str) -> None:
    slack = workspace()
    slack.page_cap = 1
    expected = (await full(make_adapter(slack)))[0][item_id].content_hash
    limited = httpx.Response(429, headers={"Retry-After": "60"})
    slack.script[method] = [limited, None, limited, None, limited]
    adapter = make_adapter(slack)
    before = slack.count(method)
    for _ in range(3):
        with pytest.raises(ConnectorRateLimitError):
            await text_of(adapter, item_id)
    assert hash_text(await text_of(adapter, item_id)) == expected
    pages = {THREAD: 3, DAY: 5}[item_id]
    assert slack.count(method) == before + 3 + pages


async def test_chosen_source_of_a_job_is_the_only_channel() -> None:
    slack = workspace()
    slack.channel("C02", "sales")
    slack.posts["C02"] = [message(at(1), "Deal")]
    source = str(uuid4())
    page = await make_adapter(slack).list_items(
        **{**arguments({}), "provider_source_id": "C02", "external_source_id": source}
    )
    assert [item.provider_item_id for item in page.items] == ["day:C02:2026-06-14"]
    assert str(page.items[0].external_source_id) == source


BAD_HISTORY: list[tuple[dict[str, Any], str]] = [
    ({"ok": True, "messages": []}, "no has_more"),
    ({"ok": True, "has_more": False}, "no messages"),
    ({"ok": True, "messages": [], "has_more": True}, "empty page"),
    ({"ok": True, "messages": [{"text": "x"}], "has_more": False}, "without a time"),
    ({"ok": True, "messages": [message(at(900), "x")], "has_more": True}, "outside"),
]


@pytest.mark.parametrize(("answer", "problem"), BAD_HISTORY)
async def test_incomplete_history_is_an_error(answer: dict[str, Any], problem: str) -> None:
    slack = workspace()
    slack.script["conversations.history"] = [answer] * 3
    with pytest.raises(ConnectorProviderUnavailableError, match=problem):
        await full(make_adapter(slack))


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ({"ok": True, "messages": [], "has_more": True}, "without a cursor"),
        (
            {"ok": True, "messages": [], "response_metadata": {"next_cursor": "a"}},
            "does not move on",
        ),
    ],
)
async def test_replies_that_do_not_move_on_are_an_error(
    answer: dict[str, Any], problem: str
) -> None:
    slack = workspace()
    slack.script["conversations.replies"] = [answer] * 3
    with pytest.raises(ConnectorProviderUnavailableError, match=problem):
        await full(make_adapter(slack))


async def test_contract_suite() -> None:
    await run_adapter_contract_suite(
        SlackConnectorAdapter(transport=workspace().transport()),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


# -- with the sync engine -------------------------------------------------------------


class _Connected(SlackConnectorAdapter):
    """The engine helpers connect without a credential, so this adds one."""

    async def list_items(self, **kwargs: Any) -> Any:
        return await super().list_items(**{**kwargs, "decrypted_credential": credential()})

    async def delta_sync(self, **kwargs: Any) -> Any:
        return await super().delta_sync(**{**kwargs, "decrypted_credential": credential()})

    async def download_file_content(self, **kwargs: Any) -> Any:
        return await super().download_file_content(
            **{**kwargs, "decrypted_credential": credential()}
        )


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


async def test_engine_syncs_changes_and_repeats_without_new_documents(db: SqliteDb) -> None:
    slack = workspace()
    adapter = _Connected(transport=slack.transport(), now=lambda: NOW, sleep=AsyncMock())
    engine = make_engine(adapter, with_bridge=True)
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)

    async def run(*, full_pass: bool = False) -> Any:
        run_id = await queue_run(db.factory, tenant, full=full_pass)
        await engine.run_sync(db.factory, sync_run_id=run_id, organization_id=tenant.org_id)
        return await load_run_row(db.factory, run_id)

    with (
        patch("app.application.outbox._publish", return_value=None),
        patch(
            "app.domains.connectors.services.ingestion_bridge._upload_to_storage", new=AsyncMock()
        ) as upload,
    ):
        first = await run()
        assert (first.status, first.items_upserted) == ("completed", 3)
        assert await item_counts(db.factory, tenant) == (3, 0)
        assert len(await outbox_rows(db.factory, tenant)) == 3
        assert slack.count("conversations.replies") == 1  # The text is not read twice.
        job = await load_job_row(db.factory, tenant.job_id)
        assert set(job.cursor_json["seen"]) == {"C01"}

        for full_pass in (False, True):
            again = await run(full_pass=full_pass)
            assert (again.status, again.items_upserted, again.items_deleted) == ("completed", 0, 0)
        assert upload.await_count == 3

        slack.posts["C01"] = [p for p in slack.posts["C01"] if "loose" not in p["text"]]
        slack.posts["C01"].append(reply(at(2), at(0.2), "Changed"))
        changed = await run()
        assert (changed.items_upserted, changed.items_deleted) == (1, 1)
        assert upload.await_count == 4
        assert await count(db.factory, ExternalItem, ExternalItem.deleted_at.is_not(None)) == 1
