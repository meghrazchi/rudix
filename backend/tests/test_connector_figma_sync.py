"""Figma: full passes, deltas, deletions, comments, and what may never be removed by mistake."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.figma import walk
from app.domains.connectors.providers.figma.adapter import FigmaConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_figma_fake import (
    CONN,
    ORG,
    FakeFigma,
    ago,
    comment,
    credential,
    pass_over,
)


@pytest.fixture
def figma() -> FakeFigma:
    fake = FakeFigma()
    fake.folders = {"10": "", "11": "10", "20": ""}
    for key in "ABC":
        fake.add_file(key, "10")
    fake.add_file("D", "11", days=90)
    fake.comments["A"] = [comment("1", "Why blue?")]
    return fake


def ids(items: list[Any]) -> list[str]:
    return [item.provider_item_id for item in items]


def hashes(items: list[Any]) -> dict[str, str]:
    return {item.provider_item_id: item.content_hash for item in items}


def live(items: list[Any]) -> dict[str, Any]:
    return {entry.provider_item_id: entry.item for entry in items if entry.item is not None}


def gone(items: list[Any]) -> set[str]:
    return {entry.provider_item_id for entry in items if entry.is_deleted}


def _refused(status: int, **headers: str) -> httpx.Response:
    return httpx.Response(status, headers=headers, json={"status": status, "err": "simulated"})


async def test_full_pass_in_small_steps(figma: FakeFigma) -> None:
    adapter = figma.adapter()
    items, last = await pass_over(adapter, credential(), page_size=2)
    assert ids(items) == [
        *("folder:10", "file:A", "comments:A", "file:B", "file:C"),
        *("folder:11", "file:D", "folder:20"),
    ]
    parents = {item.provider_item_id: item.provider_parent_id for item in items}
    assert (parents["folder:10"], parents["folder:11"]) == (None, "folder:10")
    assert (parents["file:D"], parents["comments:A"]) == ("folder:11", "file:A")
    again, _ = await pass_over(figma.adapter(), credential())
    assert hashes(again) == hashes(items)
    # Ids only: no names and no text in the cursor.
    assert set(last.next_cursor) == {"phase", "cfg", "seen"}
    assert "File" not in str(last.next_cursor) and "blue" not in str(last.next_cursor)
    # A full pass reads no file.
    assert all(r.url.path.endswith(("/comments", "/files", "/folders")) for r in figma.requests)


async def test_delta_brings_changes_and_deletions(figma: FakeFigma) -> None:
    adapter, cred = figma.adapter(), credential()
    items, last = await pass_over(adapter, cred)
    before = hashes(items)
    quiet, same = await pass_over(adapter, cred, last.next_cursor)
    assert {name: item.content_hash for name, item in live(quiet).items()} == before
    assert gone(quiet) == {"comments:B", "comments:C"}, "certainly without comments"
    assert same.next_cursor == last.next_cursor and not same.full_pass_needed

    figma.files["B"]["last_modified"] = ago(0)
    figma.comments["A"].append(comment("2", "Yes", parent_id="1"))
    del figma.files["C"]
    figma.add_file("E", "20", days=400)
    figma.comments["E"] = [comment("1", "moved here")]
    changed, end = await pass_over(adapter, cred, same.next_cursor, page_size=1)
    now = {name: item.content_hash for name, item in live(changed).items()}
    assert {name for name in now if now[name] != before.get(name)} == {
        *("file:B", "comments:A", "file:E", "comments:E")
    }
    assert {"file:C", "comments:C"} <= gone(changed)
    assert "file:C" not in end.next_cursor["seen"]


async def test_a_deleted_folder_and_a_file_moved_during_the_pass(figma: FakeFigma) -> None:
    adapter, cred = figma.adapter(), credential()
    _, last = await pass_over(adapter, cred)
    del figma.folders["11"]
    # The list of the next folder was made after the move and has the file as well.
    moved = {"files": [figma.files["A"]]}
    figma.fail["/v2/folders/20/files"] = httpx.Response(200, json=moved)
    changed, end = await pass_over(adapter, cred, last.next_cursor)
    assert {"folder:11", "file:D", "comments:D"} <= gone(changed)
    assert end.next_cursor["seen"].count("file:A") == 1


async def test_steps_are_bound_by_calls_for_comments(figma: FakeFigma) -> None:
    for number in range(40):
        figma.add_file(f"N{number:02}", "20", days=1 if number < 15 else 90)
    adapter, cred = figma.adapter(), credential(sources=["folder:1/20"])
    _, last = await pass_over(adapter, cred)
    assert figma.asked("/folders/20/files") == 4
    figma.requests.clear()
    await pass_over(adapter, cred, last.next_cursor)
    assert figma.asked("/folders/20/files") == 2, "old files need no step of their own"


async def test_a_moved_file_is_not_deleted(figma: FakeFigma) -> None:
    adapter, cred = figma.adapter(), credential()
    _, last = await pass_over(adapter, cred)
    figma.files["A"]["folder"] = "20"
    changed, _ = await pass_over(adapter, cred, last.next_cursor)
    assert live(changed)["file:A"].provider_parent_id == "folder:20"
    assert "file:A" not in gone(changed)


async def test_old_files_wait_for_a_full_pass_with_their_comments(figma: FakeFigma) -> None:
    adapter, cred = figma.adapter(), credential()
    _, last = await pass_over(adapter, cred)
    figma.comments["D"] = [comment("9", "late remark")]
    figma.files["B"]["last_modified"] = None
    figma.requests.clear()
    changed, _ = await pass_over(adapter, cred, last.next_cursor)
    assert "comments:D" not in {*live(changed), *gone(changed)}
    assert figma.asked("/files/D/comments") == 0 and figma.asked("/files/B/comments") == 1
    items, _ = await pass_over(figma.adapter(), cred)
    assert "comments:D" in ids(items)


async def test_comments_can_be_left_out(figma: FakeFigma) -> None:
    items, last = await pass_over(figma.adapter(), credential(include_comments=False))
    assert not any(name.startswith("comments:") for name in ids(items))
    assert figma.asked("/comments") == 0
    # Another setting asks for a full pass, and so does a cursor of unknown form.
    for cursor in (last.next_cursor, {"token": "x"}):
        _, page = await pass_over(figma.adapter(), credential(), cursor)
        assert page.full_pass_needed
    page = await pass_over(
        figma.adapter(),
        credential(include_comments=False),
        {**last.next_cursor, "phase": "full"},
    )
    assert page[1].full_pass_needed


async def test_changed_settings_stop_a_full_pass(figma: FakeFigma) -> None:
    adapter = figma.adapter()

    async def page(cred: dict[str, Any], cursor: dict[str, Any]) -> Any:
        return await adapter.list_items(
            organization_id=ORG,
            connection_id=CONN,
            external_source_id=CONN,
            provider_source_id=None,
            decrypted_credential=cred,
            cursor=cursor,
            page_size=5,
        )

    first = await page(credential(), {})
    kept = str(first.next_cursor)
    second = await page(credential(), first.next_cursor)
    assert str(first.next_cursor) == kept, "a repeated page starts from the same cursor"
    assert str(second.items[0].external_source_id) == CONN
    with pytest.raises(ConnectorProviderUnavailableError, match="settings changed"):
        await page(credential(sources=["team:2"]), first.next_cursor)


# -- nothing is removed by mistake ---------------------------------------------------------------


@pytest.mark.parametrize("status", [403, 404])
async def test_a_chosen_source_that_disappears_stops_the_run(figma: FakeFigma, status: int) -> None:
    for path, chosen in (
        ("/v2/teams/1/folders", "team:1"),
        ("/v2/folders/10/files", "folder:1/10"),
        ("/v2/folders/10/folders", "folder:1/10"),
    ):
        figma.fail = {path: _refused(status)}
        with pytest.raises(ConnectorPermissionError, match="A chosen Figma"):
            await pass_over(figma.adapter(), credential(sources=[chosen]))


async def test_an_inner_folder_that_disappears_is_left_out(figma: FakeFigma) -> None:
    figma.fail = {"/v2/folders/11/files": _refused(403)}
    items, last = await pass_over(figma.adapter(), credential())
    assert not {"folder:11", "file:D"} & set(ids(items))
    assert "folder:11" not in last.next_cursor["seen"]
    # Chosen by itself as well, it may not vanish silently.
    with pytest.raises(ConnectorPermissionError):
        await pass_over(figma.adapter(), credential(sources=["team:1", "folder:1/11"]))


async def test_folder_chosen_twice_is_read_once(figma: FakeFigma) -> None:
    items, _ = await pass_over(figma.adapter(), credential(sources=["folder:1/10", "team:1"]))
    assert len(ids(items)) == len(set(ids(items)))
    one, _ = await pass_over(figma.adapter(), credential(), source="folder:1/20")
    assert ids(one) == ["folder:20"]


async def test_a_folder_inside_itself_ends(figma: FakeFigma) -> None:
    figma.fail["/v2/folders/11/folders"] = httpx.Response(200, json={"folders": [{"id": "10"}]})
    items, _ = await pass_over(figma.adapter(), credential())
    assert ids(items).count("folder:10") == 1


async def test_much_missing_asks_for_a_full_pass(figma: FakeFigma) -> None:
    for number in range(20):
        figma.add_file(f"N{number}", "20")
    adapter, cred = figma.adapter(), credential()
    _, last = await pass_over(adapter, cred)
    for number in range(20):
        del figma.files[f"N{number}"]
    changed, end = await pass_over(adapter, cred, last.next_cursor)
    assert end.full_pass_needed and end.next_cursor is None
    assert not any(name.startswith("file:") for name in gone(changed))


async def test_a_file_without_key_is_an_error(figma: FakeFigma) -> None:
    figma.files["A"]["key"] = "a/b"
    with pytest.raises(ConnectorProviderUnavailableError, match="without key"):
        await pass_over(figma.adapter(), credential())


async def test_too_many_files_are_refused(
    figma: FakeFigma, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(walk, "MAX_SEEN", 4)
    with pytest.raises(ConnectorContentError, match="Choose fewer folders"):
        await pass_over(figma.adapter(), credential())


# -- comments on a bad day -------------------------------------------------------------------------


async def test_unreadable_comments_of_one_file(figma: FakeFigma) -> None:
    figma.fail = {"/v1/files/A/comments": _refused(403), "/v1/files/B/comments": _refused(400)}
    items, _ = await pass_over(figma.adapter(), credential())
    assert {"file:A", "file:B"} <= set(ids(items)) and "comments:A" not in ids(items)


async def test_a_limit_does_not_ask_twice(figma: FakeFigma) -> None:
    """The step is repeated after the wait; comments read before the limit are kept, but only
    for this connection."""
    adapter, cred = figma.adapter(), credential()
    first = await _page(adapter, cred, {})
    figma.fail["/v1/files/C/comments"] = _refused(429, **{"retry-after": "9"})
    with pytest.raises(ConnectorRateLimitError):
        await _page(adapter, cred, first.next_cursor)
    figma.fail.clear()
    await _page(adapter, cred, first.next_cursor)
    assert figma.asked("/files/A/comments") == 1
    await _page(adapter, {**cred, "connection_scope": "another"}, first.next_cursor)
    assert figma.asked("/files/A/comments") == 2


async def test_a_limit_in_the_first_chosen_folder_does_not_ask_twice(figma: FakeFigma) -> None:
    adapter, cred = figma.adapter(), credential(sources=["folder:1/10"])
    first = await _page(adapter, cred, {})
    assert figma.requests == [] and first.has_more
    figma.fail["/v1/files/C/comments"] = _refused(429)
    with pytest.raises(ConnectorRateLimitError):
        await _page(adapter, cred, first.next_cursor)
    figma.fail.clear()
    assert "file:C" in ids((await _page(adapter, cred, first.next_cursor)).items)
    assert figma.asked("/files/A/comments") == 1


async def _page(adapter: FigmaConnectorAdapter, cred: dict[str, Any], cursor: Any) -> Any:
    return await adapter.list_items(
        organization_id=ORG,
        connection_id=CONN,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=cred,
        cursor=cursor,
        page_size=10,
    )
