"""Asana: client errors, files, people, and the list of projects."""

from __future__ import annotations

from datetime import UTC
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.asana import client as client_module
from app.domains.connectors.providers.asana import normalizer
from app.domains.connectors.providers.asana.plugin import ADAPTER
from app.domains.connectors.providers.asana.registration import REGISTRATION
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
)
from tests.test_connector_asana_fake import FakeAsana, error, ok, project, task

FILE_URL = "https://s3.amazonaws.com/assets/5/Plan.pdf?X-Amz-Signature=placeholder"


def test_registration_is_read_only() -> None:
    assert REGISTRATION.oauth is not None
    assert all(scope.endswith(":read") for scope in REGISTRATION.oauth.allowed_scopes)
    assert REGISTRATION.source_field == "projects"


def test_the_clock_of_the_registered_adapter() -> None:
    assert ADAPTER._now().tzinfo is UTC


# -- errors ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, ConnectorContentError),
        (401, ConnectorAuthError),
        (402, ConnectorPermissionError),
        (403, ConnectorPermissionError),
        (408, ConnectorProviderUnavailableError),
        (429, ConnectorRateLimitError),
        (500, ConnectorProviderUnavailableError),
        (504, ConnectorProviderUnavailableError),
        (302, ConnectorContentError),
        (451, ConnectorContentError),
    ],
)
async def test_statuses(status: int, kind: type[Exception]) -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": error(status, location="https://evil.example.test/", **{"retry-after": "7"})
    }
    with pytest.raises(kind) as caught:
        await fake.full()
    assert "private words" not in str(caught.value)
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == 7
    assert {request.url.host for request in fake.requests} == {"app.asana.com"}


async def test_no_token() -> None:
    with pytest.raises(ConnectorAuthError):
        await FakeAsana(access_token="").full()


async def test_connection_trouble_names_no_address() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("app.asana.com/projects/1", request=request)

    fake = FakeAsana()
    fake.routes = {"/projects/1": broken}
    with pytest.raises(ConnectorProviderUnavailableError, match=r"\(ConnectError\)$"):
        await fake.full()


@pytest.mark.parametrize(
    ("answer", "kind", "words"),
    [
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError, "unreadable"),
        (httpx.Response(200, json=[1]), ConnectorContentError, "expected fields"),
        (httpx.Response(200, json={"data": {}}), ConnectorContentError, "without a list"),
        (httpx.Response(200, json={"data": []}), ConnectorContentError, "if more follows"),
        (
            httpx.Response(200, json={"data": [], "next_page": {}}),
            ConnectorContentError,
            "without its position",
        ),
        (ok([{"name": "no id"}]), ConnectorContentError, "without its id"),
        (ok([{"gid": "../1"}]), ConnectorContentError, "without its id"),
        (ok(["text"]), ConnectorContentError, "without its id"),
    ],
)
async def test_unusable_task_lists_never_end_silently(
    answer: httpx.Response, kind: type[Exception], words: str
) -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": answer}
    with pytest.raises(kind, match=words):
        await fake.full()


async def test_a_project_without_an_id_is_an_error() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": httpx.Response(200, json={})}
    with pytest.raises(ConnectorContentError, match="without its id"):
        await fake.full()


async def test_comments_that_repeat_a_page() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": ok([task()]),
        "/tasks/10/stories": ok([], offset="same"),
    }
    with pytest.raises(ConnectorContentError, match="again and again"):
        await fake.full()


async def test_answers_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_JSON_BYTES", 10)
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project())}
    with pytest.raises(ConnectorContentError, match="larger than the limit"):
        await fake.full()


# -- files -----------------------------------------------------------------------------------------


def _file(gid: str = "5", name: str | None = "Plan.pdf", **changes: Any) -> dict[str, Any]:
    entry = {"gid": gid, "name": name, "resource_subtype": "asana", "size": 9}
    return {**entry, "created_at": "2026-12-01T10:00:00Z", "download_url": FILE_URL, **changes}


async def test_files_follow_their_task() -> None:
    files = [
        _file(),
        _file("6", "Photo.png"),
        _file("7", resource_subtype="gdrive"),
        _file("8", size=normalizer.MAX_FILE_BYTES + 1),
        _file("9", size=0),
        _file("12", None),
        _file("13", ".pdf"),
        _file("14", "Notes.MD", size=None),
    ]
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": ok([task()]),
        "/attachments": lambda r: ok(files if r.url.params["parent"] == "10" else []),
    }
    items, _ = await fake.full()
    assert set(items) == {"project:1", "task:10", "attachment:5", "attachment:14"}
    item = items["attachment:5"]
    assert item.provider_parent_id == "task:10"
    assert item.access == items["task:10"].access
    assert (item.title, item.mime_type) == ("Plan.pdf", "application/pdf")
    assert items["attachment:14"].mime_type == "text/plain"


async def _download(fake: FakeAsana, item_id: str = "attachment:5") -> Any:
    return await fake.adapter.download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=fake.credential
    )


async def test_the_token_stays_away_from_file_storage() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/attachments/5": ok(_file()),
        "/assets/5/Plan.pdf": httpx.Response(200, content=b"%PDF"),
    }
    assert await _download(fake) == (b"%PDF", "Plan.pdf", "application/pdf")
    assert "authorization" in fake.requests[0].headers
    assert fake.requests[1].url.host == "s3.amazonaws.com"
    assert "authorization" not in fake.requests[1].headers


@pytest.mark.parametrize(
    "url",
    [
        None,
        "http://s3.amazonaws.com/a",
        "https://s3.amazonaws.com:8443/a",
        "https://user@s3.amazonaws.com/a",
        "https://evil.example.test/a",
        "https://s3.amazonaws.com.evil.example.test/a",
        "https://ec2-1-2-3-4.compute-1.amazonaws.com/a",
        "https://notasanausercontent.com/a",
        "https://169.254.169.254/latest",
        "https://s3.amazonaws.com:port/a",
    ],
)
async def test_unexpected_file_addresses_are_not_opened(url: str | None) -> None:
    fake = FakeAsana()
    fake.routes = {"/attachments/5": ok(_file(download_url=url))}
    with pytest.raises(ConnectorContentError, match="no usable address"):
        await _download(fake)
    assert len(fake.requests) == 1


@pytest.mark.parametrize(
    "host",
    [
        "asana-user-private-us-east-1.s3.amazonaws.com",
        "asana-user-private.s3.eu-central-1.amazonaws.com",
        "s3-us-west-2.amazonaws.com",
        "asanausercontent.com",
        "files.asanausercontent.com",
    ],
)
async def test_storage_addresses(host: str) -> None:
    fake = FakeAsana()
    fake.routes = {
        "/attachments/5": ok(_file(download_url=f"https://{host}/f")),
        "/f": httpx.Response(200, content=b"x"),
    }
    assert (await _download(fake))[0] == b"x"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (302, ConnectorContentError),
        (403, ConnectorContentError),
        (429, ConnectorRateLimitError),
        (503, ConnectorProviderUnavailableError),
    ],
)
async def test_file_storage_trouble(status: int, kind: type[Exception]) -> None:
    fake = FakeAsana()
    fake.routes = {
        "/attachments/5": ok(_file()),
        "/assets/5/Plan.pdf": error(status, location="https://evil.example.test/"),
    }
    with pytest.raises(kind):
        await _download(fake)
    assert len(fake.requests) == 2


async def test_file_limits_while_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.asana.adapter.MAX_FILE_BYTES", 3)
    fake = FakeAsana()
    fake.routes = {
        "/attachments/5": ok(_file(size=None)),
        "/assets/5/Plan.pdf": httpx.Response(200, content=b"four"),
    }
    with pytest.raises(ConnectorContentError, match="larger than the limit"):
        await _download(fake)
    fake.routes["/attachments/5"] = ok(_file(name="Photo.png"))
    with pytest.raises(ConnectorContentError, match="type or size"):
        await _download(fake)


@pytest.mark.parametrize("item_id", ["folder:1", "task:../1", "task", "attachment:"])
async def test_nothing_to_download(item_id: str) -> None:
    assert await _download(FakeAsana(), item_id) is None


async def test_texts_stay_with_their_connection() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project(notes="ours")), "/tasks": ok([])}
    await fake.full()
    fake.credential = {**fake.credential, "connection_scope": "another:connection"}
    fake.routes = {"/projects/1": ok(project(notes="theirs"))}
    assert "theirs" in await fake.text("project:1")


# -- people ----------------------------------------------------------------------------------------


async def _members(fake: FakeAsana, *groups: str) -> list[GroupMembers]:
    return await fake.adapter.fetch_group_members(
        group_ids=groups, decrypted_credential=fake.credential
    )


_ANN = {"gid": "7", "email": "Ann@example.test"}


async def test_members_of_projects_and_teams() -> None:
    team = [
        {"gid": "61", "user": {"gid": "8"}, "is_limited_access": False},
        {"gid": "62", "user": {"gid": "9"}, "is_limited_access": True},
        {"gid": "63", "user": {"gid": "11"}},
        {"gid": "64", "user": None, "is_limited_access": False},
    ]
    shared = {"members": [_ANN, None, {"email": "x@example.test"}], "team": {"gid": "3"}}
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project("1", "private", **shared)),
        "/projects/2": ok(project("2", "private_to_team", **shared)),
        "/projects/4": ok(project("4", "private_to_team", members=[_ANN], team=None)),
        "/teams/3/team_memberships": ok(team),
    }
    ann = AccessPrincipal.user("7", "ann@example.test")
    groups = await _members(fake, "project:1", "team:3", "project:2", "project:4")
    assert {group.group_id: group.members for group in groups} == {
        # The team is only the project's home here, not a reader.
        "project:1": (ann,),
        "project:2": (ann, AccessPrincipal.user("8")),
        "project:4": (ann,),
    }
    # A hidden team adds nobody.
    fake.routes["/teams/3/team_memberships"] = error(403)
    assert (await _members(fake, "project:2"))[0].members == (ann,)


async def test_people_of_a_public_project() -> None:
    """Asana's guests are those with an address of another domain."""
    people = [
        _ANN,
        {"gid": "8", "email": "bob@Example.test"},
        {"gid": "9", "email": "guest@example.test.evil.test"},
        {"gid": "10", "email": "guest@sub.example.test"},
        {"gid": "11", "email": None},
    ]
    guest = {"gid": "12", "email": "invited@partner.test"}
    public: dict[str, Any] = {"privacy": "public_to_workspace"}
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project("1", **public, members=[guest], team={"gid": "3"})),
        "/projects/2": ok(project("2", **public, members=[])),
        "/workspaces/30": ok(
            {"gid": "30", "is_organization": True, "email_domains": ["Example.test", ""]}
        ),
        "/users": ok(people),
    }
    ann, bob = (
        AccessPrincipal.user(g, f"{n}@example.test") for g, n in (("7", "ann"), ("8", "bob"))
    )
    groups = await _members(fake, "project:1", "project:2")
    assert [group.members for group in groups] == [
        (AccessPrincipal.user("12", "invited@partner.test"), ann, bob),
        (ann, bob),
    ]
    assert [asked["workspace"] for asked in fake.asked("/users")] == ["30"], "read once"


@pytest.mark.parametrize(
    "workspace",
    [
        ok({"gid": "30", "is_organization": False, "email_domains": ["example.test"]}),
        ok({"gid": "30", "is_organization": True}),
        ok({"gid": "30", "is_organization": True, "email_domains": []}),
        error(403),
    ],
)
async def test_without_domains_only_members_read_a_public_project(
    workspace: httpx.Response,
) -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project("1", "public_to_workspace", members=[_ANN])),
        "/workspaces/30": workspace,
        "/users": ok([{"gid": "8", "email": "bob@example.test"}, {"gid": "9", "email": ""}]),
    }
    groups = await _members(fake, "project:1")
    assert [member.provider_id for member in groups[0].members] == ["7"]


async def test_a_text_that_is_read_again_brings_its_readers() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project("1")),
        "/tasks/10": ok(task(projects=("9", "1"))),
        "/tasks/11": ok({**task("11"), "projects": None}),
    }
    found = {i: await _download(fake, i) for i in ("project:1", "task:10", "task:11")}
    assert all(isinstance(entry, Download) for entry in found.values())
    readers = {i: [r.provider_id for r in entry.access.readers] for i, entry in found.items()}
    assert readers == {
        "project:1": ["project:1"],
        "task:10": ["project:1", "project:9"],
        "task:11": [],
    }
    assert found["task:11"].access == ItemAccess.unknown()


async def test_groups_that_cannot_be_read() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": error(403),
        "/projects/2": ok(project("2")),
        "/projects/4": ok(project("4", members=[_ANN])),
        "/projects/5": error(503),
    }
    # 1 and 2 are left out: their stored people stay. 3 was deleted: nobody is left.
    groups = await _members(fake, "project:1", "project:2", "project:3", "project:4", "project:5")
    assert [(g.group_id, len(g.members)) for g in groups] == [("project:3", 0), ("project:4", 1)]
    with pytest.raises(ConnectorProviderUnavailableError):
        await _members(fake, "project:5")


# -- choosing projects ---------------------------------------------------------------------------------


async def test_projects_of_all_workspaces() -> None:
    def projects(request: httpx.Request) -> httpx.Response:
        if request.url.params["workspace"] == "31":
            return ok([])
        if "offset" in request.url.params:
            return ok([project("2", name="Budget")])
        return ok([project("1", name="Launch"), project("3", name=" ")], offset="a:b")

    fake = FakeAsana()
    fake.routes = {
        "/workspaces": ok([{"gid": "31", "name": "Home"}, {"gid": "30", "name": "Work"}]),
        "/projects": projects,
    }

    async def page(cursor: str | None = None, query: str | None = None) -> Any:
        return await fake.adapter.discover_sources(
            decrypted_credential=fake.credential, cursor=cursor, query=query, page_size=500
        )

    first = await page()
    assert [(s.provider_source_id, s.name) for s in first.sources] == [
        ("1", "Launch"),
        ("3", "Untitled project"),
    ]
    assert first.sources[0].metadata == {"workspace": "Work", "privacy": "private"}
    assert first.next_cursor == "30:a:b"
    second = await page(first.next_cursor)
    assert [s.name for s in second.sources] == ["Budget"]
    assert fake.asked("/projects")[-1]["offset"] == "a:b"
    assert fake.asked("/projects")[-1]["limit"] == "100"
    assert second.next_cursor == "31:"
    assert (await page(second.next_cursor)).next_cursor is None
    assert [s.name for s in (await page(query="LAUN")).sources] == ["Launch"]
    with pytest.raises(ConnectorContentError, match="not valid"):
        await page("99:")
    fake.routes["/workspaces"] = ok([])
    assert (await page()).sources == []
