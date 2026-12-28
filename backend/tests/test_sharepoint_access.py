"""Who can open a file in SharePoint or OneDrive: only what Microsoft Graph proves."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import http, people
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.access import (
    digest,
    item_access,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.watch import (
    FOLDERS_PER_SYNC,
    MAX_FOLDERS,
    AccessWatch,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderUnavailableError,
)
from tests.test_sharepoint_adapter_cov import _file, _ids, _install

ANN, BEN, STAFF = (f"{n}{n}{n}{n}{n}{n}{n}{n}-0000-4000-8000-000000000000" for n in "abc")
M365 = "c:0o.c|federateddirectoryclaimprovider|"
CRED = {"access_token": "tok"}


def _who(user: Any = ANN, **more: Any) -> dict[str, Any]:
    return {"user": {"id": user}, **more}


def _group(login: str | None = f"{M365}{STAFF}") -> dict[str, Any]:
    more = {"siteUser": {"id": "9", "loginName": login}} if login else {}
    return {"group": {"id": STAFF}, **more}


def _grant(identity: Any, *roles: str, **more: Any) -> dict[str, Any]:
    return {"id": "1", "roles": list(roles or ("read",)), "grantedToV2": identity, **more}


def _link(scope: str, *people_: Any, **more: Any) -> dict[str, Any]:
    link = {"scope": scope, "type": "view", **more.pop("link", {})}
    return {"roles": ["read"], "link": link, "grantedToIdentitiesV2": list(people_), **more}


ANN_READS = [AccessPrincipal.user(ANN)]
STAFF_READS = [AccessPrincipal.group(STAFF)]


@pytest.mark.parametrize(
    ("entry", "readers"),
    [
        (_grant(_who()), ANN_READS),
        (_grant(_who(), "write"), ANN_READS),
        (_grant(_who(), "owner", inheritedFrom=None), ANN_READS),
        (_grant(_who(siteUser={"loginName": "i:0#.f|membership|ann@x.test"})), ANN_READS),
        (_grant(_who(), expirationDateTime="0001-01-01T00:00:00Z"), ANN_READS),
        (_grant(_group()), STAFF_READS),
        (_grant(_group(f"c:0t.c|tenant|{STAFF.upper()}")), STAFF_READS),
        (_link("users", _who(), _group()), [*ANN_READS, *STAFF_READS]),
        (
            _grant({"siteGroup": {"id": "5"}}),
            [AccessPrincipal.group("site-group:d1:5")],
        ),
        (
            _grant({"sharePointGroup": {"id": "g"}}),
            [AccessPrincipal.group("site-group:d1:g")],
        ),
        # Nobody: not proven, not lasting, or not a right to read.
        (_grant(_who(), "sp.limited access"), []),
        (_grant(_who(), expirationDateTime="2099-01-01T00:00:00Z"), []),
        (_grant(_who(siteUser={"loginName": "c:0(.s|true"})), []),
        (_grant(_who(user=None)), []),
        (_grant(_who("x" * 256)), []),
        (_grant({"siteGroup": {"id": "5" * 256}}), []),
        (_grant({"siteUser": {"id": "3", "loginName": "c:0(.s|true"}}), []),
        (_grant({"application": {"id": ANN}}), []),
        (_grant(None, invitation={"email": "ann@x.test"}), []),
        (_grant(_group(login=None)), []),
        (_grant(_group(f"{M365}{STAFF}_o")), []),
        (_link("organization", _who()), []),
        (_link("anonymous"), []),
        (_link("existingAccess", _who()), []),
        (_link("something new", _who()), []),
        (_link("users", _who(), link={"preventsDownload": True}), []),
        (_link("users", _who(), hasPassword=True), []),
    ],
)
def test_what_a_permission_means(entry: dict[str, Any], readers: list[AccessPrincipal]) -> None:
    assert item_access([entry], drive_id="d1") == ItemAccess.restricted(readers)


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [{"id": "1", "grantedToV2": _who()}],
        [_grant("ann")],
        [_grant({"user": "ann"})],
        [{"roles": ["read"], "link": "view"}],
        [{"roles": ["read"], "link": {"scope": "users"}}],
        # One strange entry closes the file, whoever else is listed.
        [_grant(_who()), _grant({"group": []})],
    ],
)
def test_an_unclear_answer_closes_the_file(entries: list[Any]) -> None:
    assert item_access(entries, drive_id="d1") == ItemAccess.unknown()


def test_the_mark_follows_the_readers_only() -> None:
    plain = ItemAccess.restricted([AccessPrincipal.user(ANN), AccessPrincipal.group(STAFF)])
    named = ItemAccess.restricted(
        [AccessPrincipal.group(STAFF), AccessPrincipal.user(ANN, "ann@x.test")]
    )
    assert digest(plain) == digest(named) != digest(ItemAccess.restricted(ANN_READS))
    assert digest(ItemAccess.unknown()) is None


# ------------------------------------------------------------------ folders with own readers


def test_folders_are_remembered_and_compared() -> None:
    watch = AccessWatch.load(None)
    assert not watch.differs("f", "x", is_new=False), "nothing is known yet"
    watch.learn("early", "a", is_root=False)
    watch.learn("same", "r", is_root=False)
    watch.learn("root", "r", is_root=True)
    watch.learn("late", "b", is_root=False)
    watch.learn("plain", "r", is_root=False)
    watch = AccessWatch.load(watch.dump())
    assert watch.marks == {"early": "a", "late": "b"}
    assert not watch.differs("root", "r", is_new=False) and watch.differs("root", "q", is_new=True)
    assert watch.differs("early", "r", is_new=True) and not watch.differs("late", "b", is_new=False)
    assert watch.differs("plain", "c", is_new=False)
    assert not watch.differs("made now", "c", is_new=True)
    watch.learn("early", "r", is_root=False)
    watch.forget("late")
    assert watch.marks == {}


def test_every_folder_gets_its_turn_and_the_memory_has_a_limit() -> None:
    watch = AccessWatch()
    for number in range(MAX_FOLDERS + 1):
        watch.learn(f"f{number:04d}", "x", is_root=False)
    assert len(watch.marks) == MAX_FOLDERS and watch.overflow
    assert len(watch.due()) == FOLDERS_PER_SYNC, "without a root only the folders"
    watch.learn("root", "r", is_root=True)
    assert not watch.differs("unknown folder", "y", is_new=False)
    seen: set[str] = set()
    for _ in range(MAX_FOLDERS // FOLDERS_PER_SYNC):
        root, *folders = watch.due()
        assert root == "root"
        seen.update(folders)
    assert seen == set(watch.marks)
    assert len(watch.due()) == FOLDERS_PER_SYNC + 1, "and from the start again"


# ------------------------------------------------------------------ people


@pytest.mark.parametrize(
    ("user", "email"),
    [
        ({"mail": "Ann@X.test", "userPrincipalName": "ann@x.test"}, "ann@x.test"),
        ({"mail": "ann@elsewhere.test", "userPrincipalName": "ann@x.test"}, None),
        ({"mail": "ann@x.test", "userPrincipalName": "ann_y#EXT#@x.test"}, None),
        ({"mail": "ann@x.test"}, None),
        ({"mail": None, "userPrincipalName": "ann@x.test"}, None),
        ({"mail": "@x.test", "userPrincipalName": "ann@x.test"}, None),
        ({"mail": f"{'a' * 320}@x.test", "userPrincipalName": "ann@x.test"}, None),
    ],
)
def test_only_a_proven_address_counts(user: dict[str, Any], email: str | None) -> None:
    assert people.verified_email(user, frozenset({"x.test"})) == email


ORGANIZATION = {"value": [{"id": "t", "verifiedDomains": [{"name": "X.test"}, {}, "odd"]}]}


def _person(user_id: str, name: str) -> dict[str, Any]:
    address = f"{name}@x.test"
    return {"id": user_id, "mail": address, "userPrincipalName": address}


async def _listed(**more: Any) -> list[Any]:
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
        provider_source_id="drive:d1",
        cursor={},
        page_size=10,
        decrypted_credential=CRED,
        **_ids(),
        **more,
    )
    return [item.access for item in page.items]


async def test_readers_get_their_address(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/root/delta": {"value": [_file("f1"), _file("f2"), _file("f3")]},
            "/drives/d1/items/f1/permissions": {
                "value": [_grant(_who()), _grant(_who("not-an-entra-id")), _grant(_group())]
            },
            "/drives/d1/items/f2/permissions": {"value": [_link("users", _who(), _who(BEN))]},
            "/organization": ORGANIZATION,
            "/users": {"value": [_person(ANN.upper(), "ann"), {"id": BEN}]},
        },
    )
    first, second, third = await _listed()
    ann = AccessPrincipal.user(ANN, "ann@x.test")
    assert first == ItemAccess.restricted(
        [ann, AccessPrincipal.user("not-an-entra-id"), *STAFF_READS]
    )
    assert second == ItemAccess.restricted([ann, AccessPrincipal.user(BEN)])
    assert third == ItemAccess.unknown(), "its permissions cannot be found"
    [asked] = [r for r in graph.requests if r.url.path.endswith("/users")]
    assert asked.url.params["$filter"] == f"id in ('{ANN}','{BEN}')"


async def test_many_readers_are_asked_for_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [f"{n:08d}-0000-4000-8000-000000000000" for n in range(16)]
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/root/delta": {"value": [_file("f1")]},
            "/drives/d1/items/f1/permissions": {"value": [_link("users", *map(_who, ids))]},
            "/organization": ORGANIZATION,
            "/users": {"value": [_person(user, "p" + user[:8]) for user in ids]},
        },
    )
    [access] = await _listed()
    assert all(reader.email for reader in access.readers) and len(access.readers) == 16
    assert len([r for r in graph.requests if r.url.path.endswith("/users")]) == 2


@pytest.mark.parametrize("closed", ["/organization", "/users"])
async def test_without_that_permission_people_have_no_address(
    monkeypatch: pytest.MonkeyPatch, closed: str
) -> None:
    routes: dict[str, Any] = {
        "/drives/d1/root/delta": {"value": [_file("f1")]},
        "/drives/d1/items/f1/permissions": {"value": [_grant(_who())]},
        "/organization": ORGANIZATION,
        "/users": {"value": [_person(ANN, "ann")]},
    }
    _install(monkeypatch, {**routes, closed: httpx.Response(403, json={})})
    assert await _listed() == [ItemAccess.restricted(ANN_READS)]


async def test_all_pages_of_the_permissions_count(monkeypatch: pytest.MonkeyPatch) -> None:
    address = f"{http.GRAPH_BASE}/drives/d1/items/f1/permissions"
    routes: dict[str, Any] = {
        "/drives/d1/root/delta": {"value": [_file("f1")]},
        "/drives/d1/items/f1/permissions": [
            httpx.Response(200, json={"value": [], "@odata.nextLink": f"{address}?page=2"}),
            httpx.Response(200, json={"value": [_grant(_who())]}),
        ],
    }
    _install(monkeypatch, routes)
    assert await _listed() == [ItemAccess.restricted(ANN_READS)]
    # A list that never ends, or is none, is not taken for a complete one.
    for answer in ({"value": [_grant(_who())], "@odata.nextLink": address}, {"value": "none"}):
        _install(monkeypatch, {**routes, "/drives/d1/items/f1/permissions": answer})
        assert await _listed() == [ItemAccess.unknown()]


async def test_members_of_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    gone, hidden, broken = (f"{n * 8}-0000-4000-8000-000000000000" for n in "def")
    graph = _install(
        monkeypatch,
        {
            "/organization": ORGANIZATION,
            f"/groups/{STAFF}/transitiveMembers/microsoft.graph.user": {
                "value": [_person(BEN, "ben"), {"id": ANN, "mail": "ann@x.test"}, {"id": None}]
            },
            f"/groups/{hidden}/transitiveMembers/microsoft.graph.user": httpx.Response(403),
            f"/groups/{broken}/transitiveMembers/microsoft.graph.user": httpx.Response(500),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    asked = [STAFF, "site-group:d1:5", gone, hidden, broken]
    found = await adapter.fetch_group_members(group_ids=asked, decrypted_credential=CRED)
    assert {group.group_id: list(group.members) for group in found} == {
        STAFF: [AccessPrincipal.user(ANN), AccessPrincipal.user(BEN, "ben@x.test")],
        gone: [],
    }
    [request] = [r for r in graph.requests if f"/groups/{STAFF}/" in r.url.path]
    assert request.headers["consistencylevel"] == "eventual"
    assert request.url.params["$count"] == "true"

    graph.routes["/organization"] = httpx.Response(403)
    [staff] = await adapter.fetch_group_members(group_ids=[STAFF], decrypted_credential=CRED)
    assert [member.email for member in staff.members] == [None, None]
    graph.requests.clear()
    only_site_groups = ["site-group:d1:5"]
    assert not await adapter.fetch_group_members(
        group_ids=only_site_groups, decrypted_credential=CRED
    )
    assert graph.requests == []


async def test_a_personal_account_has_no_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {"/organization": {"value": []}})
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.account_link_values(decrypted_credential=CRED)
    with pytest.raises(ConnectorAuthError):
        await adapter.account_link_values(decrypted_credential={})


async def test_a_text_comes_with_its_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/items/f1": _file("f1"),
            "/drives/d1/items/f1/content": httpx.Response(200, content=b"%PDF-1"),
            "/drives/d1/items/f1/permissions": {"value": [_grant(_who())]},
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    ask = {"provider_item_id": "item:d1:f1", "mime_type": None}
    found: Any = await adapter.download_file_content(**ask, decrypted_credential=CRED)
    assert found.access == ItemAccess.restricted(ANN_READS)
    assert [r.url.path.rpartition("/")[2] for r in graph.requests] == [
        "f1",
        "content",
        "permissions",
    ]
    off = {**CRED, "permission_import_behavior": "none"}
    found = await adapter.download_file_content(**ask, decrypted_credential=off)
    assert found.access == ItemAccess.unknown()
