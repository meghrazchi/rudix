"""Confluence permissions to readers: spaces, roles, restrictions, and what cannot be read."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.confluence import client as confluence_client
from app.domains.connectors.providers.confluence import readers as readers_module
from app.domains.connectors.providers.confluence.access import (
    OPEN,
    UNREADABLE,
    Audience,
    GroupRef,
    folder_restriction,
    page_restriction,
    space_audience,
)
from app.domains.connectors.providers.confluence.adapter import ConfluenceConnectorAdapter
from app.domains.connectors.providers.confluence.client import (
    ACCESS_SCOPES,
    ConfluenceClient,
    ConfluenceNotFoundError,
    tells_readers,
)
from app.domains.connectors.providers.confluence.normalizer import normalize_comment
from app.domains.connectors.providers.confluence.people import People, RunFacts
from app.domains.connectors.providers.confluence.readers import Readers
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

CLOUD = "11111111-2222-3333-4444-555555555555"
UNKNOWN = ItemAccess.unknown()


def permission(kind: str, who: str, key: str = "read", target: str = "space") -> dict[str, Any]:
    return {
        "principal": {"type": kind, "id": who},
        "operation": {"key": key, "targetType": target},
    }


def assignment(kind: str, who: str, role: str) -> dict[str, Any]:
    return {"principal": {"principalType": kind, "principalId": who}, "roleId": role}


def limits(users: list[Any] | None = None, groups: list[Any] | None = None) -> dict[str, Any]:
    blocks = {"user": {"results": users or []}, "group": {"results": groups or []}}
    return {"restrictions": {"read": {"restrictions": blocks}}}


def page(page_id: str, space: Any = 5, **more: Any) -> dict[str, Any]:
    return {"id": page_id, "space": {"id": space}, "ancestors": [], **limits(), **more}


class Site:
    """Answers by path below ``/wiki/``. A number is a status."""

    def __init__(self) -> None:
        self.answers: dict[str, Any] = {
            "api/v2/spaces/5/permissions": [permission("user", "ann"), permission("group", "g1")],
            "api/v2/spaces/5/role-assignments": 404,
            "rest/api/group?user": [{"id": "g1"}],
            "rest/api/group?admin": [],
            "rest/api/group?site-admin": [],
            "rest/api/group/g1/membersByGroupId": [
                {"accountId": "ann", "isGuest": False},
                {"accountId": "bob", "isGuest": False},
                {"accountId": None},
            ],
        }
        self.pages: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.partition("/wiki/")[2]
        self.calls.append(path)
        if path.endswith("users-bulk"):
            asked = re.findall(r'"([\w-]+)"', request.content.decode().partition(":")[2])
            rows = [
                {"accountId": who, "accountType": "atlassian", "accountStatus": "active"}
                for who in asked
            ]
            return httpx.Response(200, json={"results": rows})
        kind = request.url.params.get("accessType")
        answer = self.answers.get(f"{path}?{kind}" if kind else path, [])
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer if isinstance(answer, dict) else {"results": answer})

    async def find(self, cql: str, expand: str, limit: int) -> list[dict[str, Any]]:
        asked = re.findall(r"\d+", cql)
        assert len(asked) == limit
        return [self.pages[page_id] for page_id in asked if page_id in self.pages]

    def client(self) -> ConfluenceClient:
        return ConfluenceClient(CLOUD, "x", timeout=5, transport=httpx.MockTransport(self))

    def readers(self, open_spaces: tuple[str, ...] = ()) -> Readers:
        return Readers(self.client(), self.find, RunFacts(), open_spaces=open_spaces)


# --- pure rules -----------------------------------------------------------------------------------


def test_space_permissions_and_roles() -> None:
    rows: list[Any] = [
        permission("user", "ann"),
        permission("user", "eve"),
        permission("user", "kim"),
        permission("user", ""),
        permission("user", "bob", key="create"),
        permission("user", "bob", target="page"),
        permission("role", "ANONYMOUS"),
        permission("role", "something new"),
        {"principal": None, "operation": {}},
        {"principal": {}, "operation": "read"},
    ]
    roles = [
        {"id": "view", "spacePermissions": ["read/space"]},
        {"id": "none", "spacePermissions": ["create/page"]},
        {"id": "odd", "spacePermissions": ["Can view"]},
        {"id": "silent"},
    ]
    assigned: list[Any] = [
        assignment("GROUP", "g1", "view"),
        assignment("ACCESS_CLASS", "all-licensed-users", "view"),
        # A role that is known not to include viewing takes the place of the permission.
        assignment("USER", "eve", "none"),
        # What a role allows is not known here, so it changes nothing.
        assignment("USER", "kim", "odd"),
        assignment("USER", "new", "silent"),
        assignment("USER", "new", "gone"),
        {"principal": None, "roleId": "view"},
    ]
    assert space_audience(rows, assigned, roles) == Audience(
        everyone=True,
        licensed=True,
        users=frozenset({"ann", "kim"}),
        groups=frozenset({"g1"}),
    )


@pytest.mark.parametrize(
    "entry",
    [
        {},
        {"restrictions": {"read": None}},
        {"restrictions": {"read": {"restrictions": {"user": {"results": []}}}}},
        {"restrictions": {"read": {"restrictions": {"user": None, "group": {"results": []}}}}},
    ],
)
def test_a_page_whose_restrictions_are_not_told_is_closed(entry: dict[str, Any]) -> None:
    assert page_restriction(entry) == UNREADABLE


def test_restrictions_of_a_page_and_of_a_folder() -> None:
    assert page_restriction(limits()) == OPEN
    named = page_restriction(limits([{"accountId": "ann"}, {}, "x"], [{"id": "g1"}]))
    assert named.audience == Audience(users=frozenset({"ann"}), groups=frozenset({"g1"}))
    # An entry without a name is still a restriction.
    assert page_restriction(limits([{}])).audience == Audience()
    rows: list[Any] = [
        {"operation": "read", "principal": {"principalType": "user", "principalId": "ann"}},
        {"operation": "read", "principal": {"principalType": "group", "principalId": "g1"}},
        {"operation": "read", "principal": {"principalType": "app", "principalId": "a1"}},
        {"operation": "update", "principal": {"principalType": "user", "principalId": "eve"}},
        {"operation": "read", "principal": None},
    ]
    assert folder_restriction(rows).audience == named.audience


def test_group_names() -> None:
    ref = GroupRef(CLOUD, "5", ("p2", "f1"))
    assert ref.encode() == f"{CLOUD}:space:5:within:f1,p2"
    assert GroupRef.decode(f"{CLOUD}:space:5:within:f1,p2") == GroupRef(CLOUD, "5", ("f1", "p2"))
    assert GroupRef.decode(f"{CLOUD}:space:5") == GroupRef(CLOUD, "5")
    assert GroupRef(CLOUD, "5", tuple(f"p{n}" for n in range(100, 200))).encode() is None
    for wrong in ("", "a:b:c", "a:space:x", "a:space:5:other:p1", "a:space:5:within:x1", "a:b"):
        assert GroupRef.decode(wrong) is None


def test_readers_need_every_scope() -> None:
    assert tells_readers({"scopes": sorted(ACCESS_SCOPES)})
    assert not tells_readers({"scopes": sorted(ACCESS_SCOPES)[1:]})
    assert not tells_readers({"scopes": None})


# --- pages ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entry", "above"),
    [
        (page("x1"), []),
        (page("1"), 403),
        (page("1"), 404),
        (page("1"), [{"id": "9", "type": "whiteboard"}]),
        (page("1"), [{"id": "", "type": "page"}]),
        (page("1", ancestors=[{"id": "9", "type": "database"}]), []),
        # More ancestors than one answer holds.
        (page("1"), {"results": [], "_links": {"next": "/x?cursor=2"}}),
        # A parent page the account cannot see.
        (page("1"), [{"id": "9", "type": "page"}]),
        (page("1", space=None), []),
        (page("1", space=6), []),
        (page("1", space=7), []),
        (page("1", restrictions=None), []),
    ],
)
async def test_a_page_stays_closed(entry: dict[str, Any], above: Any) -> None:
    site = Site()
    site.answers["api/v2/pages/1/ancestors"] = above
    site.answers["api/v2/spaces/6/permissions"] = 403
    site.answers["api/v2/spaces/7/permissions"] = 404
    assert await site.readers().of_pages([entry]) == [UNKNOWN]


@pytest.mark.parametrize(
    ("state", "permissions", "closed"),
    [
        ("OPEN", 500, False),
        ("EDIT_RESTRICTED", 500, False),
        ("VIEW_RESTRICTED", 403, True),
        ("SOMETHING_NEW", [], True),
    ],
)
async def test_the_state_of_a_folder(state: str, permissions: Any, closed: bool) -> None:
    site = Site()
    site.answers["api/v2/pages/1/ancestors"] = [{"id": "8", "type": "folder"}]
    site.answers["api/v2/folders/8/restriction-state"] = {"state": state}
    site.answers["api/v2/folders/8/permissions"] = permissions
    [access] = await site.readers().of_pages([page("1")])
    space = ItemAccess.restricted([AccessPrincipal.group(f"{CLOUD}:space:5")])
    assert access == (UNKNOWN if closed else space)


async def test_too_many_restrictions_on_the_way_close_a_page() -> None:
    site = Site()
    above = [str(10**17 + n) for n in range(20)]
    site.answers["api/v2/pages/1/ancestors"] = [{"id": one, "type": "page"} for one in above]
    site.pages = {one: page(one, **limits([{"accountId": "ann"}])) for one in above}
    assert await site.readers().of_pages([page("1")]) == [UNKNOWN]


@pytest.mark.parametrize(
    ("assigned", "roles", "closed"),
    [
        (403, [], True),
        (404, [], False),
        ([assignment("USER", "ann", "r")], 403, True),
        ([assignment("USER", "ann", "r")], 404, True),
    ],
)
async def test_roles_that_cannot_be_read(assigned: Any, roles: Any, closed: bool) -> None:
    site = Site()
    site.answers["api/v2/spaces/5/role-assignments"] = assigned
    site.answers["api/v2/space-roles"] = roles
    [access] = await site.readers().of_pages([page("1")])
    assert (access == UNKNOWN) is closed


@pytest.mark.parametrize(
    ("operations", "public"),
    [
        ({"operations": [{"operation": "use", "targetType": "application"}]}, True),
        ({"operations": [{"operation": "read", "targetType": "space"}, "x"]}, False),
        ({"operations": None}, False),
        (403, False),
    ],
)
async def test_a_space_is_public_only_when_the_site_is(operations: Any, public: bool) -> None:
    site = Site()
    site.answers["api/v2/spaces/5/permissions"] = [permission("role", "ANONYMOUS")]
    site.answers["api/v2/spaces/6/permissions"] = [permission("role", "ANONYMOUS")]
    site.answers["rest/api/user/anonymous"] = operations
    readers = site.readers()
    found = await readers.of_pages([page("1"), page("2", space=6)])
    assert [access == ItemAccess.public() for access in found] == [public, public]
    assert readers.open_spaces == ({"5", "6"} if public else set())
    assert site.calls.count("rest/api/user/anonymous") == 1
    assert await site.readers().still_open(["5"]) is public


async def test_there_is_a_limit_of_public_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readers_module, "MAX_OPEN_SPACES", 1)
    site = Site()
    site.answers["api/v2/spaces/5/permissions"] = [permission("role", "ANONYMOUS")]
    site.answers["rest/api/user/anonymous"] = {
        "operations": [{"operation": "use", "targetType": "application"}]
    }
    [access] = await site.readers(("4",)).of_pages([page("1")])
    assert access == ItemAccess.restricted([AccessPrincipal.group(f"{CLOUD}:space:5")])
    [access] = await site.readers(("5",)).of_pages([page("1")])
    assert access == ItemAccess.public()


@pytest.mark.parametrize("answer", [403, 404])
async def test_a_public_space_that_cannot_be_read_is_not_open(answer: int) -> None:
    site = Site()
    site.answers["api/v2/spaces/5/permissions"] = answer
    assert not await site.readers().still_open(["5"])
    assert await site.readers().still_open([])


# --- members --------------------------------------------------------------------------------------


def _names(groups: list[Any]) -> dict[str, list[str]]:
    return {group.group_id: [one.provider_id for one in group.members] for group in groups}


async def test_members_of_our_groups() -> None:
    site = Site()
    site.pages = {
        "1": page("1", **limits([{"accountId": "ann"}])),
        "2": page("2", **limits([], [{"id": "g2"}])),
        "3": page("3"),
    }
    site.answers["rest/api/group/g2/membersByGroupId"] = 403
    site.answers["api/v2/spaces/6/permissions"] = 403
    site.answers["api/v2/spaces/7/permissions"] = 404
    space = f"{CLOUD}:space:5"
    found = await site.readers().members(
        [
            space,
            f"{space}:within:p1,p3",
            # The group of the restriction cannot be read: not told, so the members stay.
            f"{space}:within:p2",
            # Page 4 is not visible any more, so nobody is known to pass it.
            f"{space}:within:p4",
            f"{CLOUD}:space:6",
            f"{CLOUD}:space:7",
            "another:space:5",
            "nonsense",
        ]
    )
    assert _names(found) == {
        space: ["ann", "bob"],
        f"{space}:within:p1,p3": ["ann"],
        f"{space}:within:p4": [],
        f"{CLOUD}:space:7": [],
    }


async def test_without_the_people_of_the_product_nothing_is_told() -> None:
    for broken in (403, []):
        site = Site()
        site.answers["rest/api/group?user"] = broken
        assert await site.readers().members([f"{CLOUD}:space:5"]) == []


async def test_groups_that_are_gone_or_have_an_odd_name() -> None:
    site = Site()
    site.answers["rest/api/group/g3/membersByGroupId"] = 404
    people = People(site.client(), RunFacts())
    assert await people.group("../secret") is None
    assert await people.group("g3") == {}
    assert not any("secret" in path for path in site.calls)


# --- the calls ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(401, text="Unauthorized; scope does not match"), ConnectorPermissionError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(404), ConfluenceNotFoundError),
        (httpx.Response(429), ConnectorRateLimitError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.Response(302), ConnectorContentError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
    ],
)
async def test_refusals_and_unreadable_answers(
    response: httpx.Response, error: type[Exception]
) -> None:
    for call in ("roles", "groups"):
        client = ConfluenceClient(
            CLOUD, "x", timeout=5, transport=httpx.MockTransport(lambda _: response)
        )
        with pytest.raises(error):
            await (client.roles() if call == "roles" else client.groups_with_access("user"))


async def test_the_connection_breaks() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = ConfluenceClient(CLOUD, "x", timeout=5, transport=httpx.MockTransport(broken))
    with pytest.raises(ConnectorProviderUnavailableError, match="ConnectError"):
        await client.roles()


async def test_long_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both kinds of paging, and a list that does not end."""

    def answer(request: httpx.Request) -> httpx.Response:
        asked = request.url.params
        if "start" in asked:
            rows: list[Any] = [{"id": asked["start"]}, None][: 2 if asked["start"] != "4" else 1]
            return httpx.Response(200, json={"results": rows, "limit": 2})
        following = {"next": "/x?cursor=b"} if asked.get("cursor") != "b" else {}
        rows = [{"id": asked.get("cursor", "a")}]
        return httpx.Response(200, json={"results": rows, "_links": following})

    client = ConfluenceClient(CLOUD, "x", timeout=5, transport=httpx.MockTransport(answer))
    assert await client.roles() == [{"id": "a"}, {"id": "b"}]
    groups = await client.groups_with_access("user")
    assert groups == [{"id": "0"}, {}, {"id": "2"}, {}, {"id": "4"}]
    monkeypatch.setattr(confluence_client, "_MAX_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await client.roles()
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await client.groups_with_access("user")


async def test_groups_are_not_told_without_the_scopes() -> None:
    adapter = ConfluenceConnectorAdapter()
    credential = {"access_token": "x", "cloud_id": CLOUD, "scopes": ["search:confluence"]}
    assert (
        await adapter.fetch_group_members(
            group_ids=[f"{CLOUD}:space:5"], decrypted_credential=credential
        )
        == []
    )


async def test_a_search_for_readers_reads_every_page(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = ConfluenceConnectorAdapter(transport=httpx.MockTransport(Site()))
    asked: list[str | None] = []

    async def search(*args: Any) -> tuple[list[dict[str, Any]], str | None]:
        asked.append(args[4])
        return ([page("1")], "more") if args[4] is None else ([page("2")], None)

    monkeypatch.setattr(adapter, "_search", search)
    credential = {"access_token": "x", "connection_scope": "c1"}
    readers = adapter._readers(credential, CLOUD)
    assert set(await readers.of_page_ids(["1", "2"])) == {"1", "2"}
    assert asked == [None, "more"]


def test_a_comment_without_text_is_closed_by_default() -> None:
    item = normalize_comment(
        {"id": "9", "version": {"when": "2026-12-01T10:00:00Z"}},
        page_id="1",
        page_url="https://acme.atlassian.net/wiki/x",
        organization_id=uuid4(),
        connection_id=uuid4(),
        external_source_id=None,
        sync_version=1,
    )
    assert (item.title, item.access) == ("Comment by Unknown on page 1", UNKNOWN)
