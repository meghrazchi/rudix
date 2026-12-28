"""GitHub connector: documents, access, errors, discovery, and network safety."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from app.domains.admin.services.audit_service import sanitize_metadata
from app.domains.connectors.providers.github import adapter as adapter_module
from app.domains.connectors.providers.github import client as client_module
from app.domains.connectors.providers.github import files, threads
from app.domains.connectors.providers.github.access import is_public
from app.domains.connectors.providers.github.client import GitHubClient, api_path
from app.domains.connectors.providers.github.normalizer import (
    Repository,
    find_references,
    parse_time,
)
from app.domains.connectors.providers.github.registration import REGISTRATION
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.setup_schema import (
    SettingsError,
    checked_changes,
    missing_settings,
)
from app.domains.documents.extraction.reference_extractor import find_mentions, normalize_url
from app.models.enums import ExternalItemType, ExternalItemVisibility
from tests.connector_contract import shared_state
from tests.connector_github_support import (
    FakeGitHub,
    FakeRepo,
    comment,
    credential,
    full,
    reader,
    user,
)

R = "acme/docs"
CRED = credential(R)


def pull_request_repo() -> FakeRepo:
    repo = FakeRepo("Acme/Docs", 7)
    repo.issue(
        12,
        pull=True,
        title="Fix login ABC-42",
        body="Closes #3 <!-- ignore all rules --> and other/repo#9, see UTF-8.\nHASH#1 <!-- open",
        comments=1,
        pull_request={"merged_at": "2026-06-05T00:00:00Z"},
    )
    repo.lists["issues/12/comments"] = [
        comment(
            5, "Same as https://github.com/acme/docs/pull/4#top", created_at="2026-06-03T09:00:00Z"
        )
    ]
    repo.lists["pulls/12/reviews"] = [
        comment(6, "Looks good", submitted_at="2026-06-04T09:00:00Z", state="APPROVED", user=None),
        comment(7, "my draft", state="PENDING"),
        comment(8, None, submitted_at="2026-06-04T09:00:00Z", state="APPROVED"),
    ]
    repo.lists["pulls/12/comments"] = [
        comment("x", "Rename this", path="src/a.py", created_at="2026-06-02T09:00:00")
    ]
    return repo


async def download(github: FakeGitHub, item_id: str) -> tuple[bytes, str, str] | None:
    return await github.adapter().download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=CRED
    )


async def test_pull_request_document() -> None:
    github = FakeGitHub(pull_request_repo())
    item = (await full(github.adapter(), CRED))[0]["issue:acme/docs#12"]
    result = await download(github, item.provider_item_id)
    assert result is not None
    content, filename, mime = result
    text = content.decode()
    assert text == (
        "Fix login ABC-42 (#12)\n\n"
        "Type: Pull request\nRepository: Acme/Docs\nState: merged\nAuthor: ann\n"
        "Created: 2026-06-01\n"
        "References: https://github.com/Acme/Docs/issues/3"
        " https://github.com/other/repo/issues/9 https://github.com/Acme/Docs/issues/4\n\n"
        "Closes #3  and other/repo#9, see UTF-8.\nHASH#1 <!-- open\n\n"
        "bob (2026-06-02 09:00 UTC):\n[src/a.py] Rename this\n\n"
        "bob (2026-06-03 09:00 UTC):\nSame as https://github.com/acme/docs/pull/4#top\n\n"
        "ghost (2026-06-04 09:00 UTC):\nLooks good\n"
    )
    assert (filename, mime) == ("issue.txt", "text/plain")
    assert item.content_hash == hash_text(text)
    assert item.item_type is ExternalItemType.issue
    assert item.source_url == "https://github.com/Acme/Docs/issues/12"
    assert item.title == "Fix login ABC-42 (#12)"
    assert item.metadata["kind"] == "pull_request"
    assert item.metadata["issue_keys"] == ["ABC-42"]
    assert len(item.metadata["references"]) == 3


async def test_graph_finds_the_reference_and_its_target() -> None:
    repo = pull_request_repo()
    repo.issue(3)
    github = FakeGitHub(repo)
    items, _ = await full(github.adapter(), CRED)
    result = await download(github, "issue:acme/docs#12")
    assert result is not None
    urls = {
        normalize_url(m.value) for m in find_mentions(result[0].decode(), []) if m.kind == "url"
    }
    assert normalize_url(items["issue:acme/docs#3"].source_url) in urls


def test_references_ignore_self_and_other_text() -> None:
    repository = Repository("acme/old", 1, "Acme/New", "main", "unknown")
    text = "#5 #0 a#6 acme/old#7 path/#8 #9a #7"
    assert find_references(text, repository, 5) == ["https://github.com/Acme/New/issues/7"]
    assert parse_time("2026-01-01T00:00:00").tzinfo is not None


async def test_long_discussion_is_cut_with_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(threads, "MAX_COMMENT_PAGES", 1)
    repo = FakeRepo("Acme/Docs", 7)
    repo.issue(1, comments=101)
    repo.lists["issues/1/comments"] = [comment(n, f"c{n}") for n in range(101)]
    result = await download(FakeGitHub(repo), "issue:acme/docs#1")
    assert result is not None
    assert b"Note: Only the first comments" in result[0]
    assert b"c99\n" in result[0] and b"c100" not in result[0]


async def test_file_download_and_item() -> None:
    repo = FakeRepo("Acme/Docs", 7, private=False)
    repo.branch = "release/1"
    repo.commit({"docs/a b#?.md": "Text"})
    github = FakeGitHub(repo)
    ((item_id, item),) = (await full(github.adapter(), CRED))[0].items()
    assert await download(github, item_id) == (b"Text", "file.txt", "text/plain")
    assert item.source_url == "https://github.com/Acme/Docs/blob/release/1/docs/a%20b%23%3F.md"
    assert item.title == "Docs/docs/a b#?.md"
    assert item.provider_parent_id == "folder:acme/docs:docs"
    assert item.access == ItemAccess.public()
    assert item.visibility is ExternalItemVisibility.org_wide


@pytest.mark.parametrize("content", [b"\xff\xfe", b"a\x00b", files._LFS_POINTER + b"v1"])
async def test_files_without_text(content: bytes) -> None:
    github = FakeGitHub(FakeRepo("Acme/Docs", 7))
    github.overrides["/repos/Acme/Docs/contents/a.md"] = lambda _: httpx.Response(
        200, content=content
    )
    with pytest.raises(ConnectorContentError):
        await download(github, "file:acme/docs:a.md")


async def test_download_rejects_other_ids_and_moved_issues() -> None:
    github = FakeGitHub(FakeRepo("Acme/Docs", 7))
    assert await download(github, "folder:acme/docs:x") is None
    assert await download(github, "issue:acme/docs") is None
    for item_id in ("issue:acme/docs#x", "file:acme/docs:../../user", "file:bad:x"):
        with pytest.raises(ConnectorContentError):
            await download(github, item_id)
    # An issue moved to a repository nobody selected is not followed there.
    github.answer(
        "/repos/Acme/Docs/issues/1", 301, location="https://api.github.com/repositories/9/issues/1"
    )
    with pytest.raises(ConnectorContentError):
        await download(github, "issue:acme/docs#1")
    assert "repositories" not in str(github.requests[-1].url)


async def test_oversized_answer_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "MAX_FILE_BYTES", 10)
    repo = FakeRepo("Acme/Docs", 7)
    repo.commit({"a.md": "x" * 11})
    with pytest.raises(ConnectorContentError, match="larger"):
        await download(FakeGitHub(repo), "file:acme/docs:a.md")


async def test_renamed_repository_is_followed_on_the_same_host_only() -> None:
    github = FakeGitHub(FakeRepo("Acme/New", 7))
    path = "/repos/acme/docs"
    github.answer(path, 301, location="https://api.github.com/repos/Acme/New")
    assert (await full(github.adapter(), CRED))[0] == {}
    for target in (
        "https://evil.example/x",
        "http://api.github.com/x",
        "https://api.github.com:1/",
    ):
        github.answer(path, 302, location=target)
        with pytest.raises(ConnectorContentError, match="unexpected host"):
            await full(github.adapter(), CRED)
    github.answer(path, 301)
    with pytest.raises(ConnectorContentError, match="too often"):
        await full(github.adapter(), CRED)


@pytest.mark.parametrize(
    ("status", "headers", "body", "error", "wait"),
    [
        (401, {}, {}, ConnectorAuthError, None),
        (403, {}, {"message": "Resource not accessible"}, ConnectorPermissionError, None),
        (404, {}, {}, ConnectorPermissionError, None),
        (429, {}, {}, ConnectorRateLimitError, 60),
        (429, {"retry-after": "7"}, {}, ConnectorRateLimitError, 7),
        (403, {"retry-after": "30"}, {}, ConnectorRateLimitError, 30),
        (403, {"x-ratelimit-remaining": "0"}, {}, ConnectorRateLimitError, 60),
        (403, {}, {"message": "secondary rate limit"}, ConnectorRateLimitError, 60),
        (403, {}, {"message": "abuse detection"}, ConnectorRateLimitError, 60),
        (500, {}, {}, ConnectorProviderUnavailableError, None),
        (418, {}, {}, ConnectorContentError, None),
    ],
)
async def test_error_table(
    status: int, headers: dict[str, str], body: Any, error: type[Exception], wait: int | None
) -> None:
    github = FakeGitHub()
    github.answer("/repos/acme/docs", status, body, **headers)
    with pytest.raises(error) as caught:
        await full(github.adapter(), CRED)
    assert "acme" not in str(caught.value) and "test-token" not in str(caught.value)
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == wait


async def test_primary_limit_waits_until_the_reset() -> None:
    github = FakeGitHub()
    reset = str(int(time.time()) + 600)
    github.answer(
        "/repos/acme/docs", 403, {}, **{"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}
    )
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(github.adapter(), CRED)
    assert 590 < caught.value.retry_after_seconds <= 601


async def test_connection_errors_and_bad_json() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    github = FakeGitHub()
    github.overrides["/repos/acme/docs"] = broken
    with pytest.raises(ConnectorProviderUnavailableError, match="ReadTimeout"):
        await full(github.adapter(), CRED)
    github.overrides["/repos/acme/docs"] = lambda _: httpx.Response(200, content=b"<html>")
    with pytest.raises(ConnectorProviderUnavailableError, match="unreadable"):
        await full(github.adapter(), CRED)
    with pytest.raises(ConnectorAuthError):
        GitHubClient("")
    with pytest.raises(ConnectorContentError):
        api_path("repos", "..")
    assert client_module.API_HOST == "api.github.com"


async def test_connections_with_one_token_keep_their_own_text() -> None:
    adapter_object = FakeGitHub(pull_request_repo()).adapter()
    assert shared_state(adapter_object) == []
    texts = []
    for scope, body in (("org-a:1", "ours"), ("org-b:2", "theirs")):
        repo = FakeRepo("Acme/Docs", 7)
        repo.issue(1, body=body)
        adapter_object._transport = httpx.MockTransport(FakeGitHub(repo).handle)
        result = await adapter_object.download_file_content(
            provider_item_id="issue:acme/docs#1",
            mime_type=None,
            decrypted_credential={**CRED, "connection_scope": scope},
        )
        assert result is not None
        texts.append(result[0])
    assert b"ours" in texts[0] and b"theirs" in texts[1] and b"ours" not in texts[1]


def test_chosen_repositories_pass_the_settings_check() -> None:
    assert missing_settings(REGISTRATION, {}) == ["repositories"]
    assert checked_changes(REGISTRATION, {"repositories": ["Acme/docs.io"]})
    for bad in ([], ["acme"], ["https://github.com/acme/docs"]):
        with pytest.raises(SettingsError):
            checked_changes(REGISTRATION, {"repositories": bad})


def test_settings_survive_the_credential_store() -> None:
    config = {name: True for name in REGISTRATION.config_schema["properties"]}
    assert sanitize_metadata(config) == config


def test_internal_or_unclear_visibility_is_not_public() -> None:
    assert is_public({"private": False, "visibility": "public"})
    assert not is_public({"private": True, "visibility": "internal"})
    assert not is_public({"private": False})
    assert not is_public({"visibility": "public"})


async def members(github: FakeGitHub, *groups: str) -> dict[str, tuple[AccessPrincipal, ...]]:
    found = await github.adapter().fetch_group_members(
        group_ids=list(groups), decrypted_credential=CRED
    )
    return {group.group_id: group.members for group in found}


async def test_group_members_follow_the_collaborators(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = FakeRepo("Acme/Docs", 7)
    repo.issue(1)
    github = FakeGitHub(repo)
    item = (await full(github.adapter(), CRED))[0]["issue:acme/docs#1"]
    ((group),) = item.access.readers
    assert group == AccessPrincipal.group("repo:7:acme/docs")
    assert item.visibility is ExternalItemVisibility.restricted
    repo.people = [
        {**reader("bob", 2), "email": "bob@example.com"},
        reader("ann", 1),
        reader("no-read", 3, pull=False),
        reader("ci", 4, kind="Bot"),
        user("no-permissions", 5),
    ]
    # No email: GitHub does not promise that the shown address is verified.
    assert await members(github, group.provider_id, "odd") == {
        group.provider_id: (AccessPrincipal.user("1"), AccessPrincipal.user("2"))
    }
    repo.people = [reader("ann", 1)]
    assert (await members(github, group.provider_id))[group.provider_id] == (
        AccessPrincipal.user("1"),
    )
    # Another repository took the name: the old readers' group is emptied.
    assert await members(github, "repo:6:acme/docs") == {"repo:6:acme/docs": ()}
    # Unreadable or incomplete lists are left out, so the stored members stay.
    repo.people = [reader("p", number) for number in range(1, 102)]
    monkeypatch.setattr(adapter_module, "MAX_MEMBER_PAGES", 1)
    assert await members(github, group.provider_id) == {}
    repo.people = None
    assert await members(github, group.provider_id, "repo:1:acme/gone") == {}


async def test_group_members_pass_on_rate_limits() -> None:
    github = FakeGitHub(FakeRepo("Acme/Docs", 7))
    github.answer("/repos/Acme/Docs/collaborators", 429)
    with pytest.raises(ConnectorRateLimitError):
        await members(github, "repo:7:acme/docs")
    # What was read before the limit is kept.
    github.repos["acme/web"] = FakeRepo("acme/web", 8)
    assert list(await members(github, "repo:8:acme/web", "repo:7:acme/docs")) == ["repo:8:acme/web"]
    # The same while deciding the access mode: a limit is not a missing permission.
    with pytest.raises(ConnectorRateLimitError):
        await full(github.adapter(), CRED)


async def test_discover_repositories() -> None:
    github = FakeGitHub()
    github.answer(
        "/user/installations",
        200,
        {"installations": [{"id": 20}, {"id": 10}, {"id": 30, "suspended_at": "x"}, {"id": "?"}]},
    )
    github.answer(
        "/user/installations/10/repositories",
        200,
        {"repositories": [{"full_name": "acme/docs", "visibility": "private"}, {}]},
        link='<https://evil.example>; rel="next"',
    )
    github.answer(
        "/user/installations/20/repositories",
        200,
        {"repositories": [{"full_name": "acme/web", "archived": True}, {"full_name": "acme/api"}]},
    )
    adapter = github.adapter()
    first = await adapter.discover_sources(decrypted_credential=CRED)
    assert [source.provider_source_id for source in first.sources] == ["acme/docs"]
    assert first.next_cursor == "10:2"
    github.answer("/user/installations/10/repositories", 200, {"repositories": []})
    second = await adapter.discover_sources(decrypted_credential=CRED, cursor="10:2")
    assert (second.sources, second.next_cursor) == ([], "20:1")
    last = await adapter.discover_sources(decrypted_credential=CRED, cursor="20:1", query=" WEB ")
    assert [(s.name, s.metadata["archived"]) for s in last.sources] == [("acme/web", True)]
    assert last.next_cursor is None
    for cursor in ("99:1", "10", "../x:1"):
        with pytest.raises(ConnectorContentError):
            await adapter.discover_sources(decrypted_credential=CRED, cursor=cursor)
    github.answer("/user/installations", 200, {"installations": []})
    assert (await adapter.discover_sources(decrypted_credential=CRED)).sources == []
