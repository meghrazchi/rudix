"""Miro connector: downloads, groups, and choosing boards, against handwritten answers."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.miro import boards, groups
from app.domains.connectors.providers.miro.access import board_access
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from tests.test_connector_miro import (
    BOARD,
    ORG,
    TEAM,
    Miro,
    adapter,
    board,
    credential,
    download,
    item,
)

ADDRESS = f"https://api.miro.com/v2/boards/{BOARD}/resources/55?redirect=false"


# -- downloads ------------------------------------------------------------------------


def file_answers(title: str, content: bytes, address: str = ADDRESS) -> dict[str, Any]:
    data = {"title": title, "documentUrl": address}
    return {
        f"/v2/boards/{BOARD}/documents/55": {"id": "55", "data": data},
        f"/v2/boards/{BOARD}/resources/55": {"url": "https://r.miro.com/f"},
        "r.miro.com": content,
    }


async def test_board_download_carries_the_readers_of_now() -> None:
    result = await download(adapter(Miro()), f"board:{BOARD}")
    assert result[2] == "text/plain" and b"- hello" in result[0]
    assert result.access == board_access(board(), TEAM)


@pytest.mark.parametrize(
    ("title", "content", "name", "kind"),
    [
        ("Plan.txt", b"words", "Plan.txt", "text/plain"),
        ("Scan", b"%PDF-1.7", "Scan.pdf", "application/pdf"),
    ],
)
async def test_file_download(title: str, content: bytes, name: str, kind: str) -> None:
    result = await download(adapter(Miro(**file_answers(title, content))), f"file:{BOARD}:55")
    assert tuple(result) == (content, name, kind)


async def test_files_that_cannot_be_used() -> None:
    unknown = adapter(Miro(**file_answers("Blob", b"\x00")))
    assert await download(unknown, f"file:{BOARD}:55") is None
    nowhere = adapter(Miro(**file_answers("a.txt", b"", address="")))
    refused = adapter(Miro(**{f"/v2/boards/{BOARD}/documents/55": 403}))
    closed = adapter(Miro(**{f"/v2/boards/{BOARD}": 403}))
    for target in (nowhere, refused, closed):
        with pytest.raises(ConnectorContentError):
            await download(target, f"file:{BOARD}:55")


async def test_only_chosen_things_are_downloaded() -> None:
    handler = Miro()
    target = adapter(handler)
    for item_id in ("board:other", f"page:{BOARD}", f"file:{BOARD}:x", "nonsense"):
        assert await download(target, item_id) is None
    assert await download(target, f"file:{BOARD}:55", include_documents=False) is None
    assert handler.calls == []


def test_only_documents_rudix_reads_are_listed() -> None:
    assert boards.is_readable_file(item("1", "document", title="a.DOCX"))
    assert boards.is_readable_file(item("1", "document"))
    assert not boards.is_readable_file(item("1", "document", title="a.pptx"))
    assert not boards.is_readable_file(item("1", "image", title="a.pdf"))


# -- groups ---------------------------------------------------------------------------

ORG_PATH = f"/v2/orgs/{ORG}/members"
TEAM_PATH = f"/v2/orgs/{ORG}/teams/{TEAM}/members"


def member(user_id: str, role: str = "organization_internal_user", **extra: Any) -> dict[str, Any]:
    email = f"u{user_id}@acme.example"
    return {"id": user_id, "role": role, "email": email, "active": True, **extra}


def organization(**extra: Any) -> Miro:
    people = [
        member("1", "organization_internal_admin"),
        member("2"),
        member("3", "organization_external_user"),
        member("4", "organization_team_guest_user"),
        member("5", active=False),
    ]
    team = [{"id": str(n), "role": "member"} for n in range(1, 6)]
    team += [{"id": "2", "role": "non_team"}, {"id": "77", "role": "member"}]
    board_members = [{"id": str(n), "role": "editor"} for n in (2, 3, 5, 6)]
    answers: dict[str, Any] = {
        "/v1/oauth-token": {"organization": {"id": ORG}},
        ORG_PATH: {"data": people},
        TEAM_PATH: {"data": team},
        f"/v2/boards/{BOARD}/members": {"data": board_members, "total": 4},
    }
    return Miro(**{**answers, **extra})


ASKED = [f"board:{BOARD}", f"team:{TEAM}", "organization", "team:999", "board:../x", "odd"]


async def members_of(handler: Miro, asked: list[str] = ASKED) -> dict[str, dict[str, Any]]:
    found = await adapter(handler).fetch_group_members(
        group_ids=asked, decrypted_credential=credential()
    )
    return {g.group_id: {m.provider_id: m.email for m in g.members} for g in found}


async def test_groups_give_addresses_of_internal_people_only() -> None:
    found = await members_of(organization())
    assert found == {
        f"board:{BOARD}": {"2": "u2@acme.example", "3": None, "6": None},
        f"team:{TEAM}": {"1": "u1@acme.example", "2": "u2@acme.example", "3": None},
        "organization": {"1": "u1@acme.example", "2": "u2@acme.example"},
    }


@pytest.mark.parametrize(
    "answers",
    [
        {ORG_PATH: 403},
        {"/v1/oauth-token": {}},
        {"/v1/oauth-token": 403},
    ],
)
async def test_without_the_organization_only_board_members_are_known(
    answers: dict[str, Any],
) -> None:
    found = await members_of(organization(**answers))
    assert list(found) == [f"board:{BOARD}"]
    assert set(found[f"board:{BOARD}"].values()) == {None}


async def test_deleted_and_unreadable_groups() -> None:
    gone = organization(**{f"/v2/boards/{BOARD}/members": 404, TEAM_PATH: 404})
    found = await members_of(gone)
    assert found[f"board:{BOARD}"] == {} and found[f"team:{TEAM}"] == {}
    closed = organization(**{f"/v2/boards/{BOARD}/members": 403, TEAM_PATH: 403})
    assert list(await members_of(closed)) == ["organization"]
    assert await members_of(organization(), []) == {}


@pytest.mark.parametrize(
    "answers",
    [
        {TEAM_PATH: 503},
        {TEAM_PATH: {"data": [], "cursor": "same"}},
    ],
)
async def test_trouble_keeps_what_was_read(answers: dict[str, Any]) -> None:
    assert list(await members_of(organization(**answers))) == [f"board:{BOARD}"]


async def test_endless_member_lists_are_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(groups, "_MAX_PAGES", 1)
    endless = organization(**{f"/v2/boards/{BOARD}/members": {"data": [{"id": "1"}]}})
    assert await members_of(endless, [f"board:{BOARD}"]) == {}
    longer = organization(**{TEAM_PATH: {"data": [], "cursor": "next"}})
    assert await members_of(longer, [f"team:{TEAM}"]) == {}


async def test_the_organization_is_read_once() -> None:
    handler = organization()
    target = adapter(handler)
    for _ in range(2):
        await target.fetch_group_members(
            group_ids=["organization"], decrypted_credential=credential()
        )
    assert sum(call.url.path == ORG_PATH for call in handler.calls) == 1


# -- choosing boards ------------------------------------------------------------------


async def test_boards_are_listed_and_filtered_by_name() -> None:
    listing = {"data": [{"id": "a=", "name": "Alpha"}, {"id": "b=", "name": "Beta"}], "total": 3}
    handler = Miro(**{"/v2/boards": listing})
    target = adapter(handler)
    page = await target.discover_sources(decrypted_credential=credential(), query="bet")
    assert [s.provider_source_id for s in page.sources] == ["b="]
    assert page.next_cursor == "2"
    last = await target.discover_sources(decrypted_credential=credential(), cursor="2")
    assert last.next_cursor is None
    assert handler.calls[-1].url.params["team_id"] == TEAM
    with pytest.raises(ConnectorContentError):
        await target.discover_sources(decrypted_credential=credential(), cursor="x")
