"""Freshservice connector: who may read an article or a ticket, and who is in a group."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.providers.freshservice import directory
from app.domains.connectors.providers.freshservice.access import Space, folder_access, within
from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    GroupMembers,
    ItemAccess,
    ItemAccessMode,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorRateLimitError,
    Download,
)
from tests.test_connector_freshservice_support import (
    TICKETS,
    FakeFreshservice,
    agent,
    article,
    credential,
    delta,
    folder,
    full,
    requester,
    ticket,
    workspace,
)

PUBLIC = ItemAccessMode.public_in_source
UNKNOWN = ItemAccessMode.unknown


@pytest.fixture
def desk() -> FakeFreshservice:
    return FakeFreshservice()


def ids(access: ItemAccess) -> list[str]:
    assert access.mode is ItemAccessMode.restricted
    return [reader.provider_id for reader in access.readers]


@pytest.mark.parametrize("visibility", [1, 2])
def test_open_folders(visibility: int) -> None:
    facts = [visibility, None, None, None]
    assert folder_access(facts, space=Space(), in_portal=True).mode is PUBLIC
    assert ids(folder_access(facts, space=Space(), in_portal=False)) == ["agents:0"]
    assert ids(folder_access(facts, space=Space(2, True), in_portal=True)) == ["agents:2"]


@pytest.mark.parametrize(
    ("facts", "readers"),
    [
        ([3, None, None, None], ["agents:2"]),
        ([4, [40, 41], None, None], ["department:40", "department:41"]),
        ([5, None, [50], None], ["agentgroup:2:50"]),
        ([6, None, None, [60]], ["requestergroup:60"]),
        ([4, [], None, None], []),
    ],
)
def test_limited_folders(facts: list, readers: list[str]) -> None:
    assert ids(folder_access(facts, space=Space(2), in_portal=True)) == readers


@pytest.mark.parametrize(
    "facts",
    [
        [None, None, None, None],
        [7, None, None, None],
        [True, None, None, None],
        ["1", None, None, None],
        [4, None, None, None],
        [5, None, "50", None],
        [6, None, None, ["60"]],
    ],
)
def test_what_is_not_provable_is_unknown(facts: list) -> None:
    assert folder_access(facts, space=Space(), in_portal=True).mode is UNKNOWN


def test_requesters_find_nothing_outside_a_portal() -> None:
    for facts in ([4, [40], None, None], [6, None, None, [60]]):
        assert ids(folder_access(facts, space=Space(), in_portal=False)) == []


def test_a_folder_within_another() -> None:
    def group(name: str) -> ItemAccess:
        return ItemAccess.restricted([AccessPrincipal.group(name)])

    agents, team = group("agents:0"), group("agentgroup:0:5")
    assert within(team, agents) == team
    assert within(agents, team) == team
    assert within(ItemAccess.public(), team) == team
    assert ids(within(group("department:1"), agents)) == []
    assert ids(within(ItemAccess.restricted([]), agents)) == []


async def test_access_of_every_kind_of_folder(desk: FakeFreshservice) -> None:
    desk.folders = {
        20: folder(20),
        21: folder(21, 3),
        22: folder(22, 1),
        23: folder(23, 1),
        24: folder(24, 5, group_ids=[50]),
        25: folder(25, 1),
    }
    desk.below = {
        21: [{"id": 22, "ancestry": "21"}, {"id": 23, "ancestry": "99/21"}],
        24: [{"id": 25, "ancestry": None}],
    }
    desk.articles = {n: article(n, folder=n) for n in desk.folders}

    items, _ = await full(desk.adapter(), credential())

    assert items["article:20"].access.mode is PUBLIC
    assert ids(items["article:21"].access) == ["agents:2"]
    assert ids(items["article:22"].access) == ["agents:2"]
    # A folder above that cannot be read, and an ancestry that says nothing.
    assert items["article:23"].access.mode is UNKNOWN
    assert items["article:25"].access.mode is UNKNOWN
    assert ids(items["article:24"].access) == ["agentgroup:2:50"]
    for number in desk.folders:
        download = await desk.adapter().download_file_content(
            provider_item_id=f"article:{number}",
            mime_type=None,
            decrypted_credential=credential(),
        )
        assert isinstance(download, Download)
        assert download.access == items[f"article:{number}"].access


async def test_a_listed_subfolder_is_still_limited(desk: FakeFreshservice) -> None:
    desk.below = {21: [{"id": 22, "ancestry": "21"}]}
    desk.folders[22] = folder(22)
    desk.listed = [20, 21, 22]
    desk.articles[5] = article(5, folder=22)

    items, _ = await full(desk.adapter(), credential())

    assert ids(items["article:5"].access) == ["agents:2"]


async def test_category_hidden_from_portals_and_restricted_workspace(
    desk: FakeFreshservice,
) -> None:
    desk.categories = [{"id": 10, "workspace_id": 2, "visible_in_portals": []}]
    items, _ = await full(desk.adapter(), credential())
    assert ids(items["article:1"].access) == ["agents:2"]

    desk.categories = [{"id": 10, "workspace_id": 2, "visible_in_portals": [1]}]
    desk.workspaces = [workspace(2, restricted=True)]
    items, _ = await full(desk.adapter(), credential())
    assert ids(items["article:1"].access) == ["agents:0"]


async def test_a_change_of_visibility_arrives(desk: FakeFreshservice) -> None:
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential())
    desk.folders[20] = folder(20, 3)

    changed, _, _, _ = await delta(adapter, credential(), cursor)

    assert ids(changed["article:1"].access) == ["agents:2"]


async def test_download_narrows_when_the_article_moved(desk: FakeFreshservice) -> None:
    adapter = desk.adapter()

    async def read() -> ItemAccess:
        download = await adapter.download_file_content(
            provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
        )
        assert isinstance(download, Download)
        return download.access

    assert (await read()).mode is PUBLIC
    # A new subfolder that the remembered tree does not know yet.
    desk.folders[30] = folder(30)
    desk.below = {21: [{"id": 30, "ancestry": "21"}]}
    desk.articles[1] = article(1, folder=30)
    assert ids(await read()) == ["agents:2"]


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/solutions/folders/20", httpx.Response(404)),
        ("/solutions/folders/20", httpx.Response(403, json={"code": "folder_access_denied"})),
        ("/solutions/categories/10", httpx.Response(404)),
        ("/solutions/folders/20", httpx.Response(200, json={"folder": {"id": 20}})),
        ("/solutions/folders", httpx.Response(200, json={"folders": []})),
    ],
)
async def test_download_without_provable_access(
    desk: FakeFreshservice, path: str, answer: httpx.Response
) -> None:
    desk.fail[path] = answer
    download = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert isinstance(download, Download) and download.access.mode is UNKNOWN


async def test_an_article_without_a_folder_is_unknown(desk: FakeFreshservice) -> None:
    desk.articles[1] = article(1, folder=None)  # type: ignore[arg-type]
    download = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert isinstance(download, Download) and download.access.mode is UNKNOWN


@pytest.mark.parametrize(
    "path",
    [
        "/solutions/folders/20/sub-folders",
        "/solutions/folders/22",
        "/solutions/articles",
    ],
)
async def test_one_closed_folder_does_not_end_the_run(desk: FakeFreshservice, path: str) -> None:
    desk.below = {20: [{"id": 22, "ancestry": "20"}]}
    desk.folders[22] = folder(22)
    desk.listed = [20, 21]
    desk.fail[path] = httpx.Response(403, json={"code": "folder_access_denied"})

    if path == "/solutions/articles":
        with pytest.raises(Exception, match="every solution folder"):
            await full(desk.adapter(), credential())
        return
    items, _ = await full(desk.adapter(), credential())
    assert set(items) == {"article:1", "article:2"}


@pytest.mark.parametrize(
    "path",
    [
        "/solutions/folders/20/sub-folders",
        "/solutions/folders/22",
        "/solutions/articles",
        "/solutions/folders",
    ],
)
async def test_a_folder_deleted_during_the_walk(desk: FakeFreshservice, path: str) -> None:
    desk.below = {20: [{"id": 22, "ancestry": "20"}]}
    desk.folders[22] = folder(22, deleted=True)
    desk.listed = [20, 21]
    desk.fail[path] = httpx.Response(404)

    items, cursor = await full(desk.adapter(), credential())

    assert cursor["phase"] == "done"
    assert set(items) <= {"article:1", "article:2"}


async def test_a_deleted_subfolder_is_not_used(desk: FakeFreshservice) -> None:
    desk.below = {20: [{"id": 22, "ancestry": "20"}]}
    desk.folders[22] = folder(22, deleted=True)
    desk.listed = [20, 21]
    desk.articles[5] = article(5, folder=22)

    items, _ = await full(desk.adapter(), credential())

    assert "article:5" not in items


async def test_an_unreadable_folder_elsewhere_does_not_close_a_download(
    desk: FakeFreshservice,
) -> None:
    desk.below = {21: [{"id": 22, "ancestry": "21"}]}
    desk.listed = [20, 21]
    desk.fail["/solutions/folders/22"] = httpx.Response(404)

    download = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )

    assert isinstance(download, Download) and download.access.mode is PUBLIC


async def test_ticket_readers(desk: FakeFreshservice) -> None:
    desk.tickets = {
        11: ticket(11),
        12: ticket(12, responder_id=None, requester_id=2),
        13: ticket(13, responder_id=99, requester_id=13),
        14: ticket(14, requester_id=98, responder_id=None),
        15: {k: v for k, v in ticket(15).items() if k != "responder_id"},
    }
    creds = credential(**TICKETS, history_months=120)

    items, _ = await full(desk.adapter(), creds)

    assert ids(items["ticket:11"].access) == ["11", "2"]
    emails = {r.email for r in items["ticket:11"].access.readers}
    assert emails == {"a2@acme.example.test", "r11@acme.example.test"}
    # An agent can be the requester.
    assert ids(items["ticket:12"].access) == ["2"]
    assert ids(items["ticket:13"].access) == []
    assert ids(items["ticket:14"].access) == []
    assert items["ticket:15"].access.mode is UNKNOWN

    items, _ = await full(desk.adapter(), {**creds, "include_private_notes": True})
    assert ids(items["ticket:11"].access) == ["2"]


async def test_inactive_agents_read_no_ticket(desk: FakeFreshservice) -> None:
    desk.agents[2] = agent(2, active=False)
    items, _ = await full(desk.adapter(), credential(**TICKETS, history_months=120))
    assert ids(items["ticket:11"].access) == ["11"]


async def members(desk: FakeFreshservice, *groups: str) -> dict[str, list[str]]:
    found: list[GroupMembers] = await desk.adapter().fetch_group_members(
        group_ids=list(groups), decrypted_credential=credential()
    )
    return {group.group_id: [m.provider_id for m in group.members] for group in found}


async def test_group_members(desk: FakeFreshservice) -> None:
    desk.agents[4] = agent(4, active=False, member_of=[50])
    desk.agents[5] = agent(5, workspace_ids=None, member_of=None)
    desk.requesters[14] = requester(14, is_agent=True, department_ids=[40])

    found = await members(
        desk,
        "agents:2",
        "agents:0",
        "agentgroup:2:50",
        "agentgroup:0:50",
        "department:40",
        "department:41",
        "requestergroup:60",
        "requestergroup:61",
        "something:1",
        "department:x",
        "agentgroup:50",
    )

    assert found == {
        "agents:2": ["1", "2"],
        "agents:0": ["1", "2", "3", "5"],
        "agentgroup:2:50": ["1"],
        "agentgroup:0:50": ["1", "3"],
        "department:40": ["11"],
        "department:41": [],
        # 13 is deactivated.
        "requestergroup:60": ["12"],
        "requestergroup:61": [],
    }


async def test_a_group_that_cannot_be_read_is_left_out(desk: FakeFreshservice) -> None:
    desk.fail["/agents"] = httpx.Response(403)
    desk.fail["/requesters"] = httpx.Response(403)
    assert await members(desk, "agents:2", "department:40") == {}

    del desk.fail["/requesters"]
    desk.fail["/requester_groups/60/members"] = httpx.Response(403)
    assert await members(desk, "requestergroup:60", "department:40") == {"department:40": ["11"]}


async def test_requesters_are_read_once_per_run_and_go_on_after_a_limit(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.requesters = {n: requester(n, department_ids=[40]) for n in range(100, 250)}
    adapter = desk.adapter()
    original = desk.route
    limited = [True]

    def limit_page_two(path: str, query: dict[str, str]) -> httpx.Response:
        if path == "/requesters" and query["page"] == "2" and limited.pop() if limited else False:
            return httpx.Response(429)
        return original(path, query)

    monkeypatch.setattr(desk, "route", limit_page_two)

    async def ask(group: str) -> int:
        found = await adapter.fetch_group_members(
            group_ids=[group], decrypted_credential=credential()
        )
        return len(found[0].members)

    def pages() -> list[str]:
        return [r.url.params["page"] for r in desk.requests if r.url.path.endswith("requesters")]

    with pytest.raises(ConnectorRateLimitError):
        await ask("department:40")
    assert await ask("department:40") == 150
    assert pages() == ["1", "2", "2"]
    # Another group of the same run uses the list; the same group again is a new run.
    assert await ask("department:41") == 0
    assert pages() == ["1", "2", "2"]
    desk.requesters = {100: requester(100, department_ids=[40])}
    assert await ask("department:40") == 1


async def test_a_failing_requester_group_ends_the_call(desk: FakeFreshservice) -> None:
    desk.fail["/requester_groups/60/members"] = httpx.Response(500)
    with pytest.raises(Exception, match="status 500"):
        await members(desk, "requestergroup:60")


async def test_too_many_people_or_members_is_an_error(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.requesters = {n: requester(n) for n in range(100, 250)}
    desk.agents = {n: agent(n) for n in range(100, 250)}
    desk.requester_groups = {60: list(range(100, 250))}
    monkeypatch.setattr(directory, "MAX_PAGES", 1)
    for group in ("department:40", "agents:0"):
        with pytest.raises(Exception, match="too many"):
            await members(desk, group)
    desk.requesters = {100: requester(100)}
    with pytest.raises(Exception, match="too large"):
        await members(desk, "requestergroup:60")


async def test_content_errors_are_not_swallowed(desk: FakeFreshservice) -> None:
    desk.fail["/tickets/11"] = httpx.Response(404)
    with pytest.raises(ConnectorContentError):
        await desk.adapter().download_file_content(
            provider_item_id="ticket:11",
            mime_type=None,
            decrypted_credential=credential(**TICKETS),
        )


async def test_downloads_share_the_folder_tree(desk: FakeFreshservice) -> None:
    desk.folders.update({n: folder(n) for n in range(100, 250)})
    adapter = desk.adapter()
    for number in (1, 2):
        await adapter.download_file_content(
            provider_item_id=f"article:{number}",
            mime_type=None,
            decrypted_credential=credential(),
        )
    listings = [r for r in desk.requests if r.url.path.endswith("/solutions/folders")]
    assert [r.url.params["page"] for r in listings] == ["1", "2"]


async def test_agents_alone_read_no_requesters(desk: FakeFreshservice) -> None:
    assert await members(desk, "agents:2") == {"agents:2": ["1", "2"]}
    assert not any(r.url.path.endswith("/requesters") for r in desk.requests)


async def test_folders_above_the_nearest_one_limit_too(desk: FakeFreshservice) -> None:
    desk.folders = {21: folder(21, 3), 22: folder(22), 23: folder(23)}
    desk.listed = [21, 22, 23]
    desk.below = {21: [{"id": 22, "ancestry": "21"}], 22: [{"id": 23, "ancestry": "21/22"}]}
    desk.articles = {5: article(5, folder=23)}

    items, _ = await full(desk.adapter(), credential())

    assert ids(items["article:5"].access) == ["agents:2"]


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(403, json={"code": "folder_access_denied"}), httpx.Response(404)],
)
async def test_a_listed_child_of_an_unanswered_parent_is_unknown(
    desk: FakeFreshservice, answer: httpx.Response
) -> None:
    desk.below = {21: [{"id": 22, "ancestry": "21"}]}
    desk.folders[22] = folder(22)
    desk.listed = [20, 21, 22]
    desk.articles[5] = article(5, folder=22)
    desk.fail["/solutions/folders/21/sub-folders"] = answer

    items, _ = await full(desk.adapter(), credential())
    download = await desk.adapter().download_file_content(
        provider_item_id="article:5", mime_type=None, decrypted_credential=credential()
    )

    # Nobody can tell which folders lie below the unanswered one.
    assert {items[f"article:{n}"].access.mode for n in (1, 2, 5)} == {UNKNOWN}
    assert isinstance(download, Download) and download.access.mode is UNKNOWN


async def test_an_unanswered_category_does_not_close_the_next_one(
    desk: FakeFreshservice,
) -> None:
    desk.categories.append({"id": 11, "workspace_id": 2})
    desk.folders[30] = folder(30, category_id=11)
    desk.articles[5] = article(5, folder=30)
    desk.fail["/solutions/folders/21/sub-folders"] = httpx.Response(404)

    items, _ = await full(desk.adapter(), credential())

    assert items["article:1"].access.mode is UNKNOWN
    assert items["article:5"].access.mode is PUBLIC


async def test_half_a_folder_list_is_not_used(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.categories.append({"id": 11, "workspace_id": 2})
    desk.folders[30] = folder(30, category_id=11)
    desk.articles[5] = article(5, folder=30)
    original = desk.route

    def refuse_page_two(path: str, query: dict[str, str]) -> httpx.Response:
        if path == "/solutions/folders" and query["category_id"] == "10" and query["page"] == "2":
            return httpx.Response(403, json={"code": "folder_access_denied"})
        return original(path, query)

    monkeypatch.setattr(desk, "route", refuse_page_two)

    items, _ = await full(desk.adapter(), credential(), page_size=1)

    assert set(items) == {"article:5"}


@pytest.mark.parametrize("category", [None, "10"])
async def test_a_folder_that_names_no_category_is_unknown(
    desk: FakeFreshservice, category: object
) -> None:
    desk.below = {21: [{"id": 22, "ancestry": "21"}]}
    desk.listed = [20, 21]
    desk.folders[22] = folder(22, category_id=category)
    desk.articles[5] = article(5, folder=22)

    items, _ = await full(desk.adapter(), credential())
    download = await desk.adapter().download_file_content(
        provider_item_id="article:5", mime_type=None, decrypted_credential=credential()
    )

    assert items["article:5"].access.mode is UNKNOWN
    assert isinstance(download, Download) and download.access.mode is UNKNOWN


@pytest.mark.parametrize("row", [{"id": 22}, {"id": 22, "ancestry": ""}])
async def test_a_subfolder_that_names_no_parent_is_unknown(
    desk: FakeFreshservice, row: dict
) -> None:
    desk.below = {21: [row]}
    desk.folders[22] = folder(22)
    desk.articles[5] = article(5, folder=22)

    items, _ = await full(desk.adapter(), credential())

    assert items["article:5"].access.mode is UNKNOWN


async def test_only_the_nearest_folder_named_in_an_ancestry(desk: FakeFreshservice) -> None:
    desk.folders = {21: folder(21, 3), 22: folder(22), 23: folder(23)}
    desk.listed = [21, 22, 23]
    desk.below = {21: [{"id": 22, "ancestry": "21"}], 22: [{"id": 23, "ancestry": "22"}]}
    desk.articles = {5: article(5, folder=23)}

    items, _ = await full(desk.adapter(), credential())

    assert ids(items["article:5"].access) == ["agents:2"]
