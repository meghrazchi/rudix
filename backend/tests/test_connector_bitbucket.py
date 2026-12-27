"""Bitbucket connector: documents, access, errors, choosing repositories, and network safety."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.bitbucket import adapter as adapter_module
from app.domains.connectors.providers.bitbucket import files, pull_requests
from app.domains.connectors.providers.bitbucket.access import access_mode, readers
from app.domains.connectors.providers.bitbucket.client import BitbucketClient, api_path
from app.domains.connectors.providers.bitbucket.normalizer import find_references, parse_time
from app.domains.connectors.providers.bitbucket.registration import REGISTRATION
from app.domains.connectors.providers.bitbucket.repository import Repository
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
from tests.test_connector_bitbucket_support import (
    HOST,
    KEY,
    READERS,
    REPO,
    START,
    WORKSPACE,
    FakeBitbucket,
    FakeRepo,
    comment,
    context,
    credential,
    full,
    key,
    person,
    uuid,
)

CRED = credential()
PULL = f"pull_request:{KEY}#12"
FILE = f"file:{KEY}:a.md"
SECRET = "only for the author"
READERS_OF_7 = ItemAccess.restricted([AccessPrincipal.group(f"repo:{KEY}")])


def talkative() -> FakeRepo:
    repo = FakeRepo()
    repo.pull(3)
    repo.pull(
        12,
        title="Fix login ABC-42",
        summary={"raw": "After pull request #3, UTF-8."},
        comment_count=6,
        state="MERGED",
    )
    repo.comments[12] = [
        comment(
            "See https://bitbucket.org/other/web/pull-requests/9/diff",
            created_on="2026-06-03T09:00:00+00:00",
        ),
        comment("Good", created_on="2026-06-04T09:00:00+00:00", user=None),
        comment("Rename", inline={"path": "src/a.py"}, created_on="2026-06-02T09:00:00"),
        comment("Gone", inline={}, created_on="2026-06-05T09:00:00+00:00"),
        comment(SECRET, pending=True),
        comment(SECRET, deleted=True),
        comment(None),
        comment("beep", user={"type": "app_user", "display_name": "Bot"}),
    ]
    return repo


async def download(service: FakeBitbucket, item_id: str) -> tuple[bytes, str, str] | None:
    return await service.adapter().download_file_content(
        provider_item_id=item_id, mime_type="text/plain", decrypted_credential=CRED
    )


async def test_pull_request_document() -> None:
    service = FakeBitbucket(talkative())
    items, _ = await full(service, CRED)
    item = items[PULL]
    result = await download(service, PULL)
    assert isinstance(result, Download)
    text = result[0].decode()
    assert text == (
        "Fix login ABC-42 (#12)\n\n"
        "Type: Pull request\nRepository: acme/docs\nState: merged\nAuthor: Ann\n"
        "Created: 2026-06-01\n"
        "References: https://bitbucket.org/acme/docs/pull-requests/3"
        " https://bitbucket.org/other/web/pull-requests/9\n\n"
        "After pull request #3, UTF-8.\n\n"
        "Bob (2026-06-02 09:00 UTC):\n[src/a.py] Rename\n\n"
        "Bob (2026-06-03 09:00 UTC):\n"
        "See https://bitbucket.org/other/web/pull-requests/9/diff\n\n"
        "Former user (2026-06-04 09:00 UTC):\nGood\n\n"
        "Bob (2026-06-05 09:00 UTC):\n[file] Gone\n"
    )
    assert result[1:] == ("document.txt", "text/plain")
    assert result.access == item.access == READERS_OF_7
    assert item.visibility is ExternalItemVisibility.restricted
    assert item.content_hash == hash_text(text)
    assert item.item_type is ExternalItemType.issue
    assert item.source_url == "https://bitbucket.org/acme/docs/pull-requests/12"
    assert (item.metadata["kind"], item.metadata["issue_keys"]) == ("pull_request", ["ABC-42"])
    # The graph finds the other pull request by the address in the text.
    urls = {normalize_url(m.value) for m in find_mentions(text, []) if m.kind == "url"}
    assert normalize_url(items[f"pull_request:{KEY}#3"].source_url) in urls


def test_references_leave_out_the_pull_request_itself() -> None:
    repository = Repository(KEY, "acme/docs", "main", "public")
    text = "Pull Request #5, pull request #0, #8, pull request #7a, pull request #6"
    assert find_references(text, repository, 5) == [
        "https://bitbucket.org/acme/docs/pull-requests/6"
    ]


async def test_long_discussion_is_cut_with_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pull_requests, "MAX_COMMENT_PAGES", 1)
    repo = FakeRepo()
    repo.pull(12, comment_count=101)
    repo.comments[12] = [comment(f"say {number}") for number in range(101)]
    result = await download(FakeBitbucket(repo), PULL)
    assert result is not None and b"Only the first comments are included." in result[0]
    assert b"say 99\n" in result[0] and b"say 100" not in result[0]


async def test_file_item_and_its_address() -> None:
    repo = FakeRepo()
    repo.commit({"docs/Gr\u00f6\u00dfe #1.md": "Hello"})
    repo.fields["mainbranch"] = {"name": "release/1"}
    service = FakeBitbucket(repo)
    target = {"hash": repo.head, "date": START}
    branch = {"values": [{"name": "release/1", "target": target}]}
    service.answer(f"{REPO}/refs/branches", 200, branch)
    items, _ = await full(service, CRED)
    item = items[f"file:{KEY}:docs/Gr\u00f6\u00dfe #1.md"]
    assert item.source_url == (
        "https://bitbucket.org/acme/docs/src/release%2F1/docs/Gr%C3%B6%C3%9Fe%20%231.md"
    )
    assert (item.title, item.item_type) == (
        "docs/docs/Gr\u00f6\u00dfe #1.md",
        ExternalItemType.cloud_file,
    )
    assert item.content_hash == hash_text("Hello")
    content = await download(service, item.provider_item_id)
    assert content == (b"Hello", "document.txt", "text/plain")
    assert isinstance(content, Download) and content.access == item.access


async def test_a_listed_text_is_not_read_again_and_only_once_remembered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter_module, "MAX_REMEMBERED_BYTES", 5)
    repo = FakeRepo()
    repo.commit({"a.md": "Hello", "b.md": "A longer text", "c.md": "Three"})
    service = FakeBitbucket(repo)
    adapter = service.adapter()
    await adapter.list_items(**context(CRED), cursor={}, page_size=20)
    calls = len(service.requests)

    async def read(path: str, scope: str = "org:1") -> bytes:
        result = await adapter.download_file_content(
            provider_item_id=f"file:{KEY}:{path}",
            mime_type=None,
            decrypted_credential={**CRED, "connection_scope": scope},
        )
        assert result is not None
        return result[0]

    assert await read("a.md") == b"Hello" and len(service.requests) == calls
    # Repository, branch, file; after that the file alone.
    assert await read("b.md") == b"A longer text" and len(service.requests) == calls + 3
    assert await read("a.md") == b"Hello" and len(service.requests) == calls + 4
    # Another connection gets nothing from this memory.
    assert await read("c.md", "org:2") == b"Three" and len(service.requests) == calls + 7


async def test_a_text_that_is_not_remembered_replaces_the_one_that_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter_module, "MAX_REMEMBERED_BYTES", 5)
    repo = FakeRepo()
    service = FakeBitbucket(repo)
    adapter = service.adapter()
    for text in ("Hello", "A longer text"):
        repo.commit({"a.md": text})
        await adapter.list_items(**context(CRED), cursor={}, page_size=20)
    result = await adapter.download_file_content(
        provider_item_id=FILE, mime_type=None, decrypted_credential=CRED
    )
    assert result is not None and result[0] == b"A longer text"


async def test_download_tells_that_a_repository_was_closed() -> None:
    repo = talkative()
    repo.fields["is_private"] = False
    service = FakeBitbucket(repo)
    items, _ = await full(service, CRED)
    assert items[PULL].access == ItemAccess.public()
    assert items[PULL].visibility is ExternalItemVisibility.org_wide
    repo.fields["is_private"] = True
    result = await download(service, PULL)
    assert isinstance(result, Download) and result.access == READERS_OF_7


@pytest.mark.parametrize("content", [b"\xff\xfe", b"a\x00b", b" \n", files._LFS_POINTER + b"v1"])
async def test_files_without_text(content: bytes) -> None:
    repo = FakeRepo()
    repo.commit({"a.md": "x"})
    service = FakeBitbucket(repo)
    path = f"{REPO}/src/{repo.head}/a.md"
    service.overrides[path] = lambda _: httpx.Response(200, content=content)
    assert (await full(service, CRED))[0] == {}
    with pytest.raises(ConnectorContentError, match="no text"):
        await download(service, FILE)


async def test_large_files_and_files_kept_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = FakeRepo()
    repo.commit({"a.md": "x"})
    service = FakeBitbucket(repo)
    path = f"{REPO}/src/{repo.head}/a.md"
    # Large file storage is on another host: the redirect is not followed.
    service.answer(path, 301, None, location="https://evil.example/x")
    assert (await full(service, CRED))[0] == {}
    service.overrides[path] = lambda _: httpx.Response(200, content=b"x" * 11)
    monkeypatch.setattr(files, "MAX_FILE_BYTES", 10)
    with pytest.raises(ConnectorContentError, match="too large"):
        await download(service, FILE)


async def test_download_of_other_ids() -> None:
    repo = FakeRepo()
    service = FakeBitbucket(repo)
    for item_id in (f"folder:{KEY}:docs", "file:acme/docs:a.md", f"pull_request:{KEY}#x"):
        assert await download(service, item_id) is None
    assert service.requests == []
    with pytest.raises(ConnectorContentError, match="no files"):
        await download(service, FILE)
    repo.commit({"a.md": "x"})
    with pytest.raises(ConnectorContentError, match="path is not valid"):
        await download(service, f"file:{KEY}:../../../user")


@pytest.mark.parametrize(
    ("status", "headers", "error", "wait"),
    [
        (401, {}, ConnectorAuthError, None),
        (403, {}, ConnectorPermissionError, None),
        (404, {}, ConnectorPermissionError, None),
        (429, {}, ConnectorRateLimitError, 900),
        (429, {"retry-after": "7"}, ConnectorRateLimitError, 7),
        (408, {}, ConnectorProviderUnavailableError, None),
        (502, {}, ConnectorProviderUnavailableError, None),
        (555, {}, ConnectorProviderUnavailableError, None),
        (302, {"location": "https://evil.example/x"}, ConnectorContentError, None),
        (410, {}, ConnectorContentError, None),
    ],
)
async def test_error_table(
    status: int, headers: dict[str, str], error: type[Exception], wait: int | None
) -> None:
    service = FakeBitbucket()
    service.answer(REPO, status, {"message": "acme"}, **headers)
    with pytest.raises(error) as caught:
        await full(service, CRED)
    assert "acme" not in str(caught.value) and "test-token" not in str(caught.value)
    assert len(service.requests) == 1, "a redirect is not followed"
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == wait


async def test_connection_errors_and_bad_json() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    service = FakeBitbucket()
    service.overrides[REPO] = broken
    with pytest.raises(ConnectorProviderUnavailableError, match="ReadTimeout"):
        await full(service, CRED)
    service.overrides[REPO] = lambda _: httpx.Response(200, content=b"<html>")
    with pytest.raises(ConnectorProviderUnavailableError, match="unreadable"):
        await full(service, CRED)
    with pytest.raises(ConnectorAuthError):
        BitbucketClient("")
    with pytest.raises(ConnectorContentError):
        api_path("repositories", "..")


@pytest.mark.parametrize(
    "address",
    [
        "https://evil.example/2.0/x",
        "http://api.bitbucket.org/2.0/x",
        "https://api.bitbucket.org@evil.example/2.0/x",
        "https://api.bitbucket.org/other",
    ],
)
async def test_hostile_next_address(address: str) -> None:
    service = FakeBitbucket(FakeRepo())
    service.answer(f"{REPO}/pullrequests", 200, {"values": [], "next": address})
    with pytest.raises(ConnectorContentError, match="unexpected host"):
        await full(service, CRED)
    assert {request.url.host for request in service.requests} == {"api.bitbucket.org"}


def test_nothing_is_shared_between_customers() -> None:
    assert shared_state(FakeBitbucket().adapter()) == []


def test_chosen_repositories_pass_the_settings_check() -> None:
    assert missing_settings(REGISTRATION, {}) == ["repositories"]
    assert checked_changes(REGISTRATION, {"repositories": [KEY]})
    for bad in ([], ["acme/docs"], [KEY + "/x"]):
        with pytest.raises(SettingsError):
            checked_changes(REGISTRATION, {"repositories": bad})


# -- access --------------------------------------------------------------------------------------


@pytest.mark.parametrize("is_private", [True, None, "false", 0])
def test_only_a_clear_answer_is_public(is_private: object) -> None:
    assert access_mode({"is_private": is_private}, readers_readable=True) == "people"
    assert access_mode({"is_private": is_private}, readers_readable=False) == "unknown"
    assert access_mode({}, readers_readable=False) == "unknown"
    assert access_mode({"is_private": False}, readers_readable=False) == "public"


async def test_readers_of_a_repository_without_admin_rights_are_unknown() -> None:
    repo = talkative()
    repo.people = None
    items, _ = await full(FakeBitbucket(repo), CRED)
    assert {item.access for item in items.values()} == {ItemAccess.unknown()}


def test_only_active_people_who_may_read_are_readers() -> None:
    people = [
        person(5, "admin"),
        person(3, email="c@example.com"),
        person(4, "none"),
        person(6, account_status="closed"),
        person(7, type="app_user"),
        person(8, uuid="8"),
        {"permission": "read", "user": None},
    ]
    assert readers(people) == (AccessPrincipal.user(uuid(3)), AccessPrincipal.user(uuid(5)))


async def members(service: FakeBitbucket, *groups: str) -> dict[str, list[str]]:
    found = await service.adapter().fetch_group_members(
        group_ids=list(groups), decrypted_credential=CRED
    )
    return {group.group_id: [m.provider_id for m in group.members] for group in found}


async def test_group_members(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = FakeRepo()
    service = FakeBitbucket(repo)
    group = f"repo:{KEY}"
    assert await members(service, group, "odd", "repo:odd") == {group: [uuid(1), uuid(2)]}
    repo.people = [person(2)]
    assert await members(service, group) == {group: [uuid(2)]}
    # Unreadable or incomplete lists are left out.
    repo.people = [person(number) for number in range(1, 102)]
    assert len((await members(service, group))[group]) == 101
    monkeypatch.setattr(adapter_module, "MAX_MEMBER_PAGES", 1)
    assert await members(service, group) == {}
    repo.people = None
    assert await members(service, group, f"repo:{key(8)}") == {}


async def test_group_members_pass_on_rate_limits() -> None:
    service = FakeBitbucket(FakeRepo(), FakeRepo(8, "acme/web"))
    service.answer(READERS, 429)
    ours, other = f"repo:{KEY}", f"repo:{key(8)}"
    with pytest.raises(ConnectorRateLimitError):
        await members(service, ours)
    # What was read before the limit is kept.
    assert list(await members(service, other, ours)) == [other]
    # The same while deciding the access mode: a limit is not a missing permission.
    with pytest.raises(ConnectorRateLimitError):
        await full(service, CRED)


# -- choosing repositories -----------------------------------------------------------------------

SECOND = "22222222-2222-4222-8222-222222222222"


def _workspaces(*found: str) -> dict[str, Any]:
    rows: list[Any] = [{"workspace": {"uuid": f"{{{workspace}}}"}} for workspace in found]
    return {"values": [*rows, {"workspace": None}, {"workspace": {}}]}


async def test_discover_repositories_of_every_workspace() -> None:
    service = FakeBitbucket()
    adapter = service.adapter()
    service.answer("/2.0/user/workspaces", 200, _workspaces())
    empty = await adapter.discover_sources(decrypted_credential=CRED)
    assert (empty.sources, empty.next_cursor) == ([], None)
    service.answer("/2.0/user/workspaces", 200, _workspaces(SECOND, WORKSPACE))
    first_list = f"/2.0/repositories/{{{WORKSPACE}}}"
    more = f"{HOST}/2.0/repositories/%7B{WORKSPACE}%7D?page=2"
    rows = [{"uuid": f"{{{uuid(7)}}}", "full_name": "acme/docs"}, {"full_name": "acme/odd"}, {}]
    service.answer(first_list, 200, {"values": rows, "next": more})
    first = await adapter.discover_sources(
        decrypted_credential=CRED, query=' do"cs\\ ', page_size=5
    )
    assert [(s.provider_source_id, s.name, s.url) for s in first.sources] == [
        (KEY, "acme/docs", "https://bitbucket.org/acme/docs")
    ]
    asked = service.requests[-1].url.params
    assert (asked["role"], asked["q"], asked["pagelen"]) == ("member", 'name ~ "docs"', "10")
    service.answer(first_list, 200, {"values": []})
    second = await adapter.discover_sources(decrypted_credential=CRED, cursor=first.next_cursor)
    assert service.requests[-1].url.params["page"] == "2"
    assert (second.sources, second.next_cursor) == ([], SECOND)
    service.answer(f"/2.0/repositories/{{{SECOND}}}", 200, {"values": []})
    last = await adapter.discover_sources(decrypted_credential=CRED, cursor=second.next_cursor)
    assert last.next_cursor is None
    for bad in (uuid(9), f"{WORKSPACE}|https://evil.example/", f"{WORKSPACE}|{HOST}/2.0/user"):
        with pytest.raises(ConnectorContentError, match="cursor"):
            await adapter.discover_sources(decrypted_credential=CRED, cursor=bad)


def test_times_without_a_zone_are_utc() -> None:
    assert parse_time("2026-06-01T00:00:00") == parse_time(START)
