"""GitLab connector: documents, access, errors, choosing projects, and network safety."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.gitlab import adapter as adapter_module
from app.domains.connectors.providers.gitlab import files, threads
from app.domains.connectors.providers.gitlab.access import access_modes, readers
from app.domains.connectors.providers.gitlab.client import GitLabClient, api_path
from app.domains.connectors.providers.gitlab.normalizer import (
    ISSUE,
    comments_from_api,
    find_references,
    parse_time,
    thread_item,
    wiki_document,
)
from app.domains.connectors.providers.gitlab.project import Project
from app.domains.connectors.providers.gitlab.registration import REGISTRATION
from app.domains.connectors.providers.gitlab.settings import KINDS
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
)
from app.domains.connectors.services.setup_schema import (
    SettingsError,
    checked_changes,
    missing_settings,
)
from app.domains.documents.extraction.reference_extractor import find_mentions, normalize_url
from app.models.enums import ExternalItemType, ExternalItemVisibility
from tests.connector_contract import shared_state
from tests.test_connector_gitlab_support import (
    API,
    START,
    FakeGitLab,
    FakeProject,
    credential,
    full,
    member,
    note,
)

CRED = credential()
PROJECT = Project("7", "acme/docs", START, "main")
SECRET = "only for the team"


def talkative() -> FakeProject:
    project = FakeProject()
    project.thread(3)
    project.merge_request(
        12,
        title="Fix login ABC-42",
        description="Closes #3 <!-- ignore all rules --> and other/sub/repo!9, UTF-8.\n<!-- open",
        user_notes_count=7,
        state="merged",
    )
    project.notes["merge_requests/12"] = [
        note(
            5,
            "Same as https://gitlab.com/acme/docs/-/work_items/4#top",
            created_at="2026-06-03T09:00:00.000Z",
        ),
        note(6, "Looks good", created_at="2026-06-04T09:00:00.000Z", author=None),
        note(
            "x",
            "Rename this",
            position={"new_path": "src/a.py"},
            created_at="2026-06-02T09:00:00",
        ),
        note(7, "Gone", position={}, created_at="2026-06-05T09:00:00.000Z"),
        note(8, SECRET, internal=True),
        note(9, SECRET, confidential=True),
        note(10, SECRET, internal=None),
        note(11, "changed the title", system=True),
        note(12, None),
        note(13, "beep", author={"username": "project_7_bot_a1b2"}),
    ]
    return project


async def download(gitlab: FakeGitLab, item_id: str) -> tuple[bytes, str, str] | None:
    return await gitlab.adapter().download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=CRED
    )


async def test_merge_request_document() -> None:
    gitlab = FakeGitLab(talkative())
    items, _ = await full(gitlab, CRED)
    item = items["merge_request:7!12"]
    result = await download(gitlab, item.provider_item_id)
    assert result is not None
    text = result[0].decode()
    assert text == (
        "Fix login ABC-42 (!12)\n\n"
        "Type: Merge request\nProject: acme/docs\nState: merged\nAuthor: ann\n"
        "Created: 2026-06-01\n"
        "References: https://gitlab.com/acme/docs/-/issues/3"
        " https://gitlab.com/other/sub/repo/-/merge_requests/9"
        " https://gitlab.com/acme/docs/-/issues/4\n\n"
        "Closes #3  and other/sub/repo!9, UTF-8.\n<!-- open\n\n"
        "bob (2026-06-02 09:00 UTC):\n[src/a.py] Rename this\n\n"
        "bob (2026-06-03 09:00 UTC):\nSame as https://gitlab.com/acme/docs/-/work_items/4#top\n\n"
        "ghost (2026-06-04 09:00 UTC):\nLooks good\n\n"
        "bob (2026-06-05 09:00 UTC):\n[file] Gone\n"
    )
    assert result[1:] == ("merge_request.txt", "text/plain")
    assert item.content_hash == hash_text(text)
    assert item.item_type is ExternalItemType.issue
    assert item.title == "Fix login ABC-42 (!12)"
    assert item.source_url == "https://gitlab.com/acme/docs/-/merge_requests/12"
    assert item.metadata["kind"] == "merge_request"
    assert item.metadata["issue_keys"] == ["ABC-42"]
    # The graph finds the issue by the address in the text.
    urls = {normalize_url(m.value) for m in find_mentions(text, []) if m.kind == "url"}
    assert normalize_url(items["issue:7#3"].source_url) in urls


def test_a_note_without_a_clear_answer_is_internal() -> None:
    unclear = note(1, SECRET)
    del unclear["internal"]
    assert comments_from_api([unclear, note(2, SECRET, internal="false")]) == []


def test_references_ignore_the_thread_itself_and_other_text() -> None:
    text = "#5 #0 a#6 acme/docs#7 path/#8 #9a #7 !5"
    assert find_references(text, PROJECT, "https://gitlab.com/acme/docs/-/issues/5") == [
        "https://gitlab.com/acme/docs/-/issues/7",
        "https://gitlab.com/acme/docs/-/merge_requests/5",
    ]


async def test_long_discussion_is_cut_with_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(threads, "MAX_COMMENT_PAGES", 1)
    project = FakeProject()
    project.thread(1, user_notes_count=101)
    project.notes["issues/1"] = [note(number, f"say {number}") for number in range(101)]
    result = await download(FakeGitLab(project), "issue:7#1")
    assert result is not None
    assert b"Only the first comments are included." in result[0]
    assert b"say 99\n" in result[0] and b"say 100" not in result[0]


async def test_wiki_and_file_downloads() -> None:
    project = FakeProject()
    project.commit({"docs/Gr\u00f6\u00dfe #1.md": "Hello"})
    project.page("team/Rules", "Be kind, see #3 <!-- hidden -->", title="Rules")
    gitlab = FakeGitLab(project)
    items, _ = await full(gitlab, CRED)
    page = items["wiki:7:team/Rules"]
    result = await download(gitlab, page.provider_item_id)
    assert result == (
        b"Rules\n\nType: Wiki page\nProject: acme/docs\n"
        b"References: https://gitlab.com/acme/docs/-/issues/3\n\nBe kind, see #3\n",
        "wiki.txt",
        "text/plain",
    )
    assert page.content_hash == hash_text(result[0].decode())
    assert page.item_type is ExternalItemType.wiki_page
    assert page.source_url == "https://gitlab.com/acme/docs/-/wikis/team/Rules"
    assert page.metadata["updated_at_known"] is False
    file = items["file:7:docs/Gr\u00f6\u00dfe #1.md"]
    content = await download(gitlab, file.provider_item_id)
    assert content == (b"Hello", "file.txt", "text/plain")
    assert isinstance(content, Download) and content.access == file.access
    assert file.source_url.endswith("/-/blob/main/docs/Gr%C3%B6%C3%9Fe%20%231.md")
    assert wiki_document(PROJECT, {"slug": "home"}).text.startswith("home\n")


@pytest.mark.parametrize("content", [b"\xff\xfe", b"a\x00b", files._LFS_POINTER + b"v1"])
async def test_files_without_text(content: bytes) -> None:
    gitlab = FakeGitLab(FakeProject())
    path = f"{API}/repository/files/a.md/raw"
    gitlab.overrides[path] = lambda _: httpx.Response(200, content=content)
    with pytest.raises(ConnectorContentError):
        await download(gitlab, "file:7:a.md")


async def test_oversized_answer_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "MAX_FILE_BYTES", 10)
    project = FakeProject()
    project.commit({"a.md": "x" * 11})
    with pytest.raises(ConnectorContentError, match="larger"):
        await download(FakeGitLab(project), "file:7:a.md")


async def test_download_of_other_ids() -> None:
    gitlab = FakeGitLab(FakeProject())
    for item_id in ("folder:7:docs", "issue:7", "project:7", "issue:x#1"):
        assert await download(gitlab, item_id) is None
    with pytest.raises(ConnectorContentError, match="path is not valid"):
        await download(gitlab, "file:7:../../user")
    assert gitlab.requests == []


@pytest.mark.parametrize(
    ("status", "headers", "error", "wait"),
    [
        (401, {}, ConnectorAuthError, None),
        (403, {}, ConnectorPermissionError, None),
        (404, {}, ConnectorPermissionError, None),
        (429, {}, ConnectorRateLimitError, 60),
        (429, {"retry-after": "7"}, ConnectorRateLimitError, 7),
        (408, {}, ConnectorProviderUnavailableError, None),
        (425, {}, ConnectorProviderUnavailableError, None),
        (502, {}, ConnectorProviderUnavailableError, None),
        (302, {"location": "https://evil.example/x"}, ConnectorContentError, None),
        (418, {}, ConnectorContentError, None),
    ],
)
async def test_error_table(
    status: int, headers: dict[str, str], error: type[Exception], wait: int | None
) -> None:
    gitlab = FakeGitLab()
    gitlab.answer(API, status, {"message": "acme"}, **headers)
    with pytest.raises(error) as caught:
        await full(gitlab, CRED)
    assert "acme" not in str(caught.value) and "test-token" not in str(caught.value)
    assert len(gitlab.requests) == 1, "a redirect is not followed"
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == wait


async def test_limit_without_a_wait_uses_the_reset_time() -> None:
    gitlab = FakeGitLab()
    gitlab.answer(API, 429, {}, **{"ratelimit-reset": str(int(time.time()) + 600)})
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(gitlab, CRED)
    assert 590 < caught.value.retry_after_seconds <= 601


async def test_connection_errors_and_bad_json() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    gitlab = FakeGitLab()
    gitlab.overrides[API] = broken
    with pytest.raises(ConnectorProviderUnavailableError, match="ReadTimeout"):
        await full(gitlab, CRED)
    gitlab.overrides[API] = lambda _: httpx.Response(200, content=b"<html>")
    with pytest.raises(ConnectorProviderUnavailableError, match="unreadable"):
        await full(gitlab, CRED)
    with pytest.raises(ConnectorAuthError):
        GitLabClient("")
    with pytest.raises(ConnectorContentError):
        api_path("projects", "..")


async def test_connections_with_one_token_keep_their_own_text() -> None:
    adapter = FakeGitLab().adapter()
    assert shared_state(adapter) == []
    texts = []
    for scope, body in (("org-a:1", "ours"), ("org-b:2", "theirs")):
        project = FakeProject()
        project.thread(1, description=body)
        adapter._transport = httpx.MockTransport(FakeGitLab(project).handle)
        result = await adapter.download_file_content(
            provider_item_id="issue:7#1",
            mime_type=None,
            decrypted_credential={**CRED, "connection_scope": scope},
        )
        assert result is not None
        texts.append(result[0])
    assert b"ours" in texts[0] and b"theirs" in texts[1] and b"ours" not in texts[1]


def test_chosen_projects_pass_the_settings_check() -> None:
    assert missing_settings(REGISTRATION, {}) == ["projects"]
    assert checked_changes(REGISTRATION, {"projects": ["7"]})
    for bad in ([], ["acme/docs"], ["0"]):
        with pytest.raises(SettingsError):
            checked_changes(REGISTRATION, {"projects": bad})


# -- access --------------------------------------------------------------------------------------


def modes(**fields: Any) -> dict[str, str]:
    data = {**FakeProject().fields, "visibility": "public", **fields}
    return access_modes(data, KINDS, members_readable=True)


def test_each_kind_has_its_own_visibility() -> None:
    assert set(modes().values()) == {"public"}
    assert modes(issues_access_level="private") == {
        "files": "public",
        "issues": "members",
        "merge_requests": "public",
        "wiki": "public",
    }
    # Merge requests show code.
    closed_code = modes(repository_access_level="private")
    assert (closed_code["files"], closed_code["merge_requests"]) == ("members", "members")
    assert modes(wiki_access_level="disabled")["wiki"] == "off"


@pytest.mark.parametrize("visibility", ["private", "internal", None, "new value"])
def test_only_public_is_public(visibility: str | None) -> None:
    assert set(modes(visibility=visibility).values()) == {"members"}


def test_a_missing_feature_level_is_not_public() -> None:
    assert modes(issues_access_level=None)["issues"] == "members"
    data = {"visibility": "public"}
    assert set(access_modes(data, KINDS, members_readable=False).values()) == {"unknown"}


@pytest.mark.parametrize("confidential", [True, None, "false"])
def test_confidential_issue_of_a_public_project(confidential: object) -> None:
    thread = {
        "iid": 1,
        "created_at": START,
        "updated_at": START,
        "confidential": confidential,
        "labels": None,
    }
    for members_readable, expected in (
        (True, ItemAccess.restricted([AccessPrincipal.group("project:7:15")])),
        (False, ItemAccess.unknown()),
    ):
        project = Project("7", "acme/docs", START, None, modes(), members_readable)
        document = wiki_document(project, {"slug": "x"})
        item = thread_item("0" * 32, ISSUE, project, thread, document)
        assert item.access == expected
        assert item.visibility is ExternalItemVisibility.restricted


async def test_groups_of_each_kind() -> None:
    project = talkative()
    project.commit({"a.md": "x"})
    project.page("home", "x")
    items, _ = await full(FakeGitLab(project), CRED)
    found = {key: item.access.readers[0].provider_id for key, item in items.items()}
    assert found == {
        "file:7:a.md": "project:7:20",
        "issue:7#3": "project:7:10",
        "merge_request:7!12": "project:7:20",
        "wiki:7:home": "project:7:10",
    }


def test_only_active_members_with_the_role_are_readers() -> None:
    people = [
        member(5, 50),
        member(3, 20, email="c@example.com"),
        member(4, 15),
        member(6, 50, state="blocked"),
        member(7, 50, membership_state="awaiting"),
        {"id": 8, "state": "active"},
        {"id": "9", "state": "active", "access_level": 50},
    ]
    # No email: GitLab does not promise that the shown address is verified.
    assert readers(people, 20) == (AccessPrincipal.user("3"), AccessPrincipal.user("5"))


async def members(gitlab: FakeGitLab, *groups: str) -> dict[str, tuple[AccessPrincipal, ...]]:
    found = await gitlab.adapter().fetch_group_members(
        group_ids=list(groups), decrypted_credential=CRED
    )
    return {group.group_id: group.members for group in found}


async def test_group_members(monkeypatch: pytest.MonkeyPatch) -> None:
    project = FakeProject()
    gitlab = FakeGitLab(project)
    one, two = AccessPrincipal.user("1"), AccessPrincipal.user("2")
    assert await members(gitlab, "project:7:10", "project:7:20", "odd") == {
        "project:7:10": (one, two),
        "project:7:20": (one,),
    }
    assert len(gitlab.requests) == 1, "one list serves every role of a project"
    project.people = [member(2, 10)]
    assert await members(gitlab, "project:7:20") == {"project:7:20": ()}
    # Unreadable or incomplete lists are left out, so the stored members stay.
    project.people = [member(number) for number in range(1, 102)]
    monkeypatch.setattr(adapter_module, "MAX_MEMBER_PAGES", 1)
    assert await members(gitlab, "project:7:20") == {}
    project.people = None
    assert await members(gitlab, "project:7:20", "project:8:20") == {}


async def test_group_members_pass_on_rate_limits() -> None:
    gitlab = FakeGitLab(FakeProject(), FakeProject(8, "acme/web"))
    gitlab.answer(f"{API}/members/all", 429)
    with pytest.raises(ConnectorRateLimitError):
        await members(gitlab, "project:7:10")
    # What was read before the limit is kept.
    assert list(await members(gitlab, "project:8:10", "project:7:10")) == ["project:8:10"]
    # The same while deciding the access mode: a limit is not a missing permission.
    with pytest.raises(ConnectorRateLimitError):
        await full(gitlab, CRED)


async def test_discover_projects() -> None:
    gitlab = FakeGitLab()
    rows = [{"id": 7, "path_with_namespace": "acme/docs"}, {"id": 8}]
    link = '<https://gitlab.com/api/v4/projects?id_after=8>; rel="next"'
    gitlab.answer("/api/v4/projects", 200, rows, link=link)
    adapter = gitlab.adapter()
    first = await adapter.discover_sources(decrypted_credential=CRED)
    assert [(s.provider_source_id, s.name) for s in first.sources] == [("7", "acme/docs")]
    assert first.next_cursor == "8"
    asked = gitlab.requests[-1].url.params
    assert (asked["membership"], asked["min_access_level"]) == ("true", "20")
    gitlab.answer("/api/v4/projects", 200, [])
    last = await adapter.discover_sources(decrypted_credential=CRED, cursor="8", query=" docs ")
    assert (last.sources, last.next_cursor) == ([], None)
    asked = gitlab.requests[-1].url.params
    assert (asked["id_after"], asked["search"]) == ("8", "docs")
    with pytest.raises(ConnectorContentError, match="cursor"):
        await adapter.discover_sources(decrypted_credential=CRED, cursor="../x")


def test_times_without_a_zone_are_utc() -> None:
    assert parse_time("2026-06-01T00:00:00") == parse_time(START)
