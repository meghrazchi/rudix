"""Box delta pass: the event stream, moves, deletions, and when a full pass is needed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.box import adapter as box_adapter
from app.domains.connectors.providers.box.delta import classify
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from tests.test_connector_box_support import (
    FakeBox,
    call_args,
    credential,
    delta_pass,
    full_pass,
    standard_box,
)


async def started(box: FakeBox) -> dict[str, Any]:
    _, cursor = await full_pass(box.adapter())
    return cursor


async def test_no_events_keeps_the_position() -> None:
    box = standard_box()
    changes, cursor = await delta_pass(box.adapter(), await started(box))
    assert changes == []
    assert (cursor["phase"], cursor["pos"]) == ("delta", "0")
    assert (await delta_pass(box.adapter(), cursor))[1]["pos"] == "0"


async def test_edit_move_delete_and_duplicates() -> None:
    box = standard_box()
    cursor = await started(box)
    box.files["1"]["sha1"] = "edited"
    box.event("ITEM_UPLOAD", "file", "1")
    box.event("ITEM_UPLOAD", "file", "1")  # the same chunk
    box.files["3"]["parent_id"] = "20"  # moved out
    box.event("ITEM_MOVE", "file", "3")
    box.files["4"]["parent_id"] = "11"  # moved in
    box.event("ITEM_MOVE", "file", "4")
    box.files["2"]["item_status"] = "trashed"
    box.event("ITEM_TRASH", "file", "2")
    box.event("ITEM_TRASH", "file", "999")  # gone entirely
    box.event("ITEM_PREVIEW", "user", "5")

    changes, after = await delta_pass(box.adapter(), cursor)
    state = {c.provider_item_id: c for c in changes}
    assert len(changes) == 5  # duplicates in one chunk are read once
    assert state["file:1"].item is not None
    assert state["file:4"].item.provider_parent_id == "folder:11"
    for gone in ("file:2", "file:3", "file:999"):
        assert state[gone].is_deleted
    assert after["pos"] == str(len(box.events))


async def test_forbidden_file_is_revoked_and_filtered_file_removed() -> None:
    box = standard_box()
    cursor = await started(box)
    box.fail["/files/1"] = httpx.Response(403)
    box.files["3"]["name"] = "now.png"
    box.event("ITEM_UPLOAD", "file", "1")
    box.event("ITEM_RENAME", "file", "3")
    changes, _ = await delta_pass(box.adapter(), cursor)
    assert changes[0].permission_revoked
    assert changes[1].is_deleted


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("ITEM_MOVE", "folder"),
        ("ITEM_TRASH", "folder"),
        ("ITEM_UNDELETE_VIA_TRASH", "folder"),
        ("COLLAB_REMOVE_COLLABORATOR", "folder"),
        ("COLLABORATION_ROLE_CHANGE", "user"),
        ("ITEM_TRASH", "unknown"),
    ],
)
async def test_changes_to_many_items_ask_for_a_full_pass(name: str, kind: str) -> None:
    box = standard_box()
    cursor = await started(box)
    box.event(name, kind, "11")
    changes, after = await delta_pass(box.adapter(), cursor)
    assert (changes, after) == ([], {})


def test_events_that_change_nothing_here() -> None:
    events: list[Any] = [
        "junk",
        {"event_type": "ITEM_CREATE", "source": {"type": "folder", "id": "1"}},
        {"event_type": "ITEM_TRASH", "source": {"type": "web_link", "id": "1"}},
        {"event_type": "LOCK_DESTROY", "source": None},
        {"event_type": "ITEM_MOVE", "source": {"item_type": "file", "item_id": "7"}},
    ]
    changes = classify(events)
    assert (changes.file_ids, changes.needs_full_pass) == (["7"], False)


def _aged(cursor: dict[str, Any], **ages: timedelta) -> dict[str, Any]:
    return {**cursor, **{k: (datetime.now(UTC) - v).isoformat() for k, v in ages.items()}}


async def test_untrusted_cursors_ask_for_a_full_pass_without_reading() -> None:
    box = standard_box()
    full = await started(box)
    _, cursor = await delta_pass(box.adapter(), full)
    old = [
        _aged(cursor, read_at=timedelta(days=14)),
        _aged(cursor, full_at=timedelta(days=2)),
        _aged(full, started=timedelta(days=2)),
        {**cursor, "pos": ""},
        {**cursor, "read_at": None},
        {**cursor, "full_at": None},
        {**cursor, "cfg": "changed"},
        {"token": "something-else"},
    ]
    box.requests.clear()
    assert (await box.adapter().delta_sync(**call_args({}))).full_pass_needed
    for stale in old:
        assert (await delta_pass(box.adapter(), stale))[1] == {}
    assert not box.requests
    changed = credential(folder_ids=["20"])
    assert (await delta_pass(box.adapter(), cursor, decrypted_credential=changed))[1] == {}


@pytest.mark.parametrize("status", [400, 403])
async def test_refused_position_or_no_event_access(status: int) -> None:
    box = standard_box()
    cursor = await started(box)
    box.fail["/events"] = httpx.Response(status)
    assert (await delta_pass(box.adapter(), cursor))[1] == {}
    # The full pass still works, and its cursor leads to another full pass.
    again = await started(box)
    assert again["pos"] == ""
    assert (await delta_pass(box.adapter(), again))[1] == {}


async def test_broken_event_answers_are_errors() -> None:
    box = standard_box()
    cursor = await started(box)
    box.fail["/events"] = httpx.Response(200, json={"entries": []})
    with pytest.raises(ConnectorProviderUnavailableError):
        await delta_pass(box.adapter(), cursor)
    box.fail["/events"] = httpx.Response(200, json={"entries": [{}], "next_stream_position": "0"})
    with pytest.raises(ConnectorProviderUnavailableError):
        await delta_pass(box.adapter(), cursor)


async def test_a_stream_that_never_ends_continues_next_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    box = standard_box()
    cursor = await started(box)
    for _ in range(6):
        box.event("ITEM_UPLOAD", "file", "1")
    monkeypatch.setattr(box_adapter, "_MAX_CHUNKS_PER_RUN", 2)
    _, after = await delta_pass(box.adapter(), cursor)
    assert (after["pos"], after["chunks"]) == ("4", 0)
    _, after = await delta_pass(box.adapter(), after)
    assert after["pos"] == "6"
