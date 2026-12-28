"""Azure DevOps connector: settings, calls and their errors, discovery, downloads, texts."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.azure_devops import (
    client as client_module,
)
from app.domains.connectors.providers.azure_devops import git, walker
from app.domains.connectors.providers.azure_devops.client import (
    AzureDevOpsClient,
    AzureNotFoundError,
    api_path,
)
from app.domains.connectors.providers.azure_devops.config import (
    AzureDevOpsSettings,
    ProjectRef,
    guid,
    is_organization,
    number,
    parse_project,
)
from app.domains.connectors.providers.azure_devops.normalizer import (
    GitSource,
)
from app.domains.connectors.providers.azure_devops.registration import REGISTRATION
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_azure_devops_fake import (
    KEY,
    P1,
    P2,
    R1,
    REF,
    W1,
    FakeAzure,
    arguments,
    comment,
    connect,
    credential,
    full_pass,
    load,
)

REPO = GitSource("repo", R1, "Code", R1, "main")
SINCE = datetime(2026, 1, 1, tzinfo=UTC)
README = f"file:{KEY}:{R1}:/README.md"


@pytest.fixture
def azure() -> FakeAzure:
    fake = FakeAzure()
    fake.repo()
    fake.wiki()
    fake.item(1)
    return fake


# -- settings ------------------------------------------------------------------------------------


def test_registration_asks_for_read_scopes_only() -> None:
    oauth = REGISTRATION.oauth
    assert oauth is not None
    names = {scope.rpartition("/")[2] for scope in oauth.required_scopes}
    assert names == {"vso.profile", "vso.work", "vso.wiki", "vso.code"}
    assert set(oauth.default_scopes) == {"offline_access", *oauth.required_scopes}


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("acme", True),
        ("a", True),
        ("Acme-2", True),
        ("a" * 49, True),
        ("a" * 50, False),
        ("-acme", False),
        ("acme-", False),
        ("acme.evil.test", False),
        ("acme/..", False),
        ("acme\n", False),
        ("", False),
        (None, False),
    ],
)
def test_organization_names(value: object, valid: bool) -> None:
    assert is_organization(value) is valid
    assert (parse_project(f"{value}/{P1}") is not None) is (valid or value is None)


def test_ids() -> None:
    assert guid(P1.upper()) == P1 and guid("x") is None and guid(None) is None
    assert [number(v) for v in (5, "5", 0, "05", True, -1, 2**31, None)] == [5, 5, *[None] * 6]
    assert parse_project(f"ACME/{R1.upper()}") == ProjectRef("acme", R1)


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"projects": []}, "choose at least one"),
        ({"projects": "acme"}, "choose at least one"),
        ({"projects": [f"acme/{P1}"] * 101}, "At most 100"),
        ({"projects": ["acme/One"]}, "organization/project id"),
        ({"projects": [f"https://evil.test/{P1}"]}, "organization/project id"),
        ({"projects": [KEY, f"other/{P2}"]}, "one Azure DevOps organization"),
        ({"include_files": "yes"}, "include_files must be true or false"),
        ({"history_months": 0}, "history_months must be 1 to 120"),
        ({"history_months": "1.5"}, "history_months must be 1 to 120"),
        (
            {"include_wikis": False, "include_work_items": "false", "include_files": False},
            "at least one kind",
        ),
    ],
)
async def test_bad_settings_are_named(
    azure: FakeAzure, config: dict[str, Any], message: str
) -> None:
    with pytest.raises(ConnectorContentError, match=message):
        await azure.adapter().list_items(**arguments(credential(**config), {}, 10))
    assert azure.requests == []


def test_settings_have_defaults_and_a_job_can_name_its_project() -> None:
    blank = {"projects": [KEY], "history_months": "", "include_files": ""}
    settings = AzureDevOpsSettings.load(blank, f"acme/{P2}")
    assert settings == AzureDevOpsSettings((ProjectRef("acme", P2),), True, True, True, False, 12)


# -- calls -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (203, ConnectorAuthError),
        (302, ConnectorAuthError),
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, AzureNotFoundError),
        (408, ConnectorProviderUnavailableError),
        (503, ConnectorProviderUnavailableError),
        (400, ConnectorContentError),
    ],
)
async def test_statuses(azure: FakeAzure, status: int, error: type[Exception]) -> None:
    secret = {"message": "TF401019: customer text", "typeKey": "Some"}
    azure.answer(f"/projects/{P1}", status, secret, Location="https://evil.test/")
    with pytest.raises(error) as raised:
        await full_pass(azure.adapter())
    assert "customer text" not in str(raised.value) and P1 not in str(raised.value)
    assert {request.url.host for request in azure.requests} == {"dev.azure.com"}


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"Retry-After": "17"}, 17, 17),
        ({"X-RateLimit-Reset": lambda: str(int(time.time()) + 100)}, 98, 100),
        ({"X-RateLimit-Reset": lambda: str(int(time.time()) + 9999)}, 300, 300),
        ({"X-RateLimit-Reset": "1"}, 1, 1),
        ({"X-RateLimit-Reset": "soon"}, 60, 60),
        ({}, 60, 60),
    ],
)
async def test_the_limit(azure: FakeAzure, headers: dict[str, Any], low: int, high: int) -> None:
    shown = {name: value() if callable(value) else value for name, value in headers.items()}
    azure.answer(f"/projects/{P1}", 429, **shown)
    with pytest.raises(ConnectorRateLimitError) as raised:
        await full_pass(azure.adapter())
    assert low <= (raised.value.retry_after_seconds or 0) <= high


async def test_a_short_pause_is_waited_out(
    azure: FakeAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", sleep)
    azure.answer(f"/projects/{P1}", 200, {"name": "One", "visibility": "x"}, Retry_After="3")
    adapter = azure.adapter()
    page = await adapter.list_items(**arguments(credential(), {}, 10))
    assert page.has_more and waited == []
    page = await adapter.list_items(**arguments(credential(), page.next_cursor or {}, 10))
    assert page.items and len(waited) == 1 and 2 < waited[0] <= 3


async def test_a_pause_that_is_over_costs_nothing(azure: FakeAzure) -> None:
    pauses: ScopedMemory[float] = ScopedMemory()
    pauses.put(credential(), "pause_until", 0.0)
    async with AzureDevOpsClient(credential(), pauses=pauses) as client:
        assert client.calls == 0


async def test_no_token() -> None:
    with pytest.raises(ConnectorAuthError, match="no access token"):
        AzureDevOpsClient({"access_token": " "}, pauses=ScopedMemory())


async def test_no_connection(azure: FakeAzure) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("proxy.internal refused", request=request)

    azure.overrides[f"/projects/{P1}"] = fail
    with pytest.raises(ConnectorProviderUnavailableError, match=r"\(ConnectError\)"):
        await full_pass(azure.adapter())


@pytest.mark.parametrize(
    ("body", "error", "message"),
    [
        (b"<html>", ConnectorProviderUnavailableError, "unreadable"),
        (b"[]", ConnectorContentError, "without the expected fields"),
        (b"{}", ConnectorContentError, "without a list"),
        (b'{"value": [1]}', ConnectorContentError, "without a list"),
        (b" " * 200, ConnectorContentError, "larger than the limit"),
    ],
)
async def test_strange_answers(
    azure: FakeAzure,
    monkeypatch: pytest.MonkeyPatch,
    body: bytes,
    error: type[Exception],
    message: str,
) -> None:
    monkeypatch.setattr(client_module, "MAX_JSON_BYTES", 150)
    azure.overrides["/repositories"] = lambda _: httpx.Response(200, content=body)
    async with connect(azure) as client:
        with pytest.raises(error, match=message):
            await git.read_repositories(client, REF)


@pytest.mark.parametrize("body", [b"x" * 100_000, b"[]", b"no json"])
async def test_an_error_text_is_read_in_part_only(azure: FakeAzure, body: bytes) -> None:
    azure.overrides["/repositories"] = lambda _: httpx.Response(404, content=body)
    async with connect(azure) as client:
        with pytest.raises(AzureNotFoundError) as raised:
            await git.read_repositories(client, REF)
    assert raised.value.kind == ""


async def test_a_batch_without_a_list(azure: FakeAzure) -> None:
    azure.answer("/workitemsbatch", 200, {})
    async with connect(azure) as client:
        with pytest.raises(ConnectorContentError, match="without a list"):
            await client.read_work_items(REF, [1])


def test_paths_cannot_be_left() -> None:
    assert api_path("acme", "a/../b?x#y") == "/acme/a%2F..%2Fb%3Fx%23y"
    for bad in ("", ".", ".."):
        with pytest.raises(ConnectorContentError):
            api_path("acme", bad)


# -- discovery ---------------------------------------------------------------------------------------


async def test_discovery_goes_through_all_organizations(azure: FakeAzure) -> None:
    azure.accounts = ["Acme", "acme", "evil.test/x", None, "zeta", "closed"]
    azure.projects[P2] = {"name": "Two", "visibility": "public"}
    azure.projects["not-an-id"] = {"name": "Three"}
    azure.answer("/closed/_apis/projects", 401)
    azure.answer("/zeta/_apis/projects", 200, {"value": []})
    adapter, cursor, found, pages = azure.adapter(), None, [], 0
    while pages == 0 or cursor:
        page = await adapter.discover_sources(
            decrypted_credential=credential(), cursor=cursor, page_size=2
        )
        found += page.sources
        cursor, pages = page.next_cursor, pages + 1
    assert [(s.provider_source_id, s.name) for s in found] == [
        (KEY, "acme / One"),
        (f"acme/{P2}", "acme / Two"),
    ]
    assert found[1].metadata == {"visibility": "public"}
    asked = {path.split("/")[1] for path in azure.paths() if path.endswith("/projects")}
    assert asked == {"acme", "closed", "zeta"} and pages == 4
    page = await adapter.discover_sources(decrypted_credential=credential(), query=" TWO ")
    assert [source.name for source in page.sources] == ["acme / Two"]


async def test_discovery_without_an_organization(azure: FakeAzure) -> None:
    azure.accounts = []
    page = await azure.adapter().discover_sources(decrypted_credential=credential())
    assert (page.sources, page.next_cursor) == ([], None)


@pytest.mark.parametrize("cursor", ["other:0", "acme", "acme:-1", "acme:0/../x"])
async def test_discovery_refuses_a_foreign_cursor(azure: FakeAzure, cursor: str) -> None:
    with pytest.raises(ConnectorContentError, match="cursor"):
        await azure.adapter().discover_sources(decrypted_credential=credential(), cursor=cursor)


async def test_discovery_needs_a_profile(azure: FakeAzure) -> None:
    azure.answer("/profiles/me", 200, {"id": "me"})
    with pytest.raises(ConnectorContentError, match="profile"):
        await azure.adapter().discover_sources(decrypted_credential=credential())


# -- downloads ---------------------------------------------------------------------------------------


async def test_texts_are_the_same_with_and_without_memory(
    azure: FakeAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    azure.comments[1] = [comment(1, "<p>Me too</p>")]
    azure.item(1)
    azure.pull(1, description="x" * 400)
    adapter, config = azure.adapter(), credential(include_pull_requests=True)
    items, _ = await full_pass(adapter, config)
    texts = [key for key in items if key.startswith(("workitem:", "pull:"))]
    assert len(texts) == 2
    azure.requests.clear()
    remembered = [await load(azure, key, adapter) for key in texts]
    assert azure.requests == []
    assert [await load(azure, key, adapter) for key in texts] == remembered
    assert "Me too" in "".join(remembered) and "Full text" in "".join(remembered)
    await full_pass(adapter, config)  # remembered, and the next listing must not leave it behind
    monkeypatch.setattr(walker, "MAX_REMEMBERED_TEXT", 10)
    await full_pass(adapter, config)
    azure.requests.clear()
    assert [await load(azure, key, adapter) for key in texts] == remembered
    assert azure.requests != []


async def test_files_and_pages(azure: FakeAzure) -> None:
    adapter = azure.adapter()
    assert await load(azure, README, adapter) == "Hello"
    assert await load(azure, README, adapter) == "Hello"
    assert await load(azure, f"page:{KEY}:{W1}:/Home.md", adapter) == "Start"
    assert sum(path.endswith(f"/repositories/{R1}") for path in azure.paths()) == 1


async def test_a_deleted_work_item(azure: FakeAzure) -> None:
    with pytest.raises(ConnectorContentError, match="deleted"):
        await load(azure, f"workitem:{KEY}:77")


@pytest.mark.parametrize("item_id", ["issue:x", f"issue:{KEY}:1", "file:evil.test/x:1", ""])
async def test_ids_of_others(azure: FakeAzure, item_id: str) -> None:
    assert (
        await azure.adapter().download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=credential()
        )
        is None
    )


@pytest.mark.parametrize(
    "item_id",
    [
        f"file:{KEY}:x:/a.md",
        f"file:{KEY}:{R1}:a.md",
        f"workitem:{KEY}:0",
        f"pull:{KEY}:{R1}:x",
        f"pull:{KEY}:x:1",
    ],
)
async def test_broken_ids(azure: FakeAzure, item_id: str) -> None:
    with pytest.raises(ConnectorContentError, match="id is not valid"):
        await load(azure, item_id)
    assert azure.requests == []


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"\xff\xfe", "not UTF-8"),
        (b" \n", "no text"),
        (b"a\x00b", "no text"),
        (b"version https://git-lfs.github.com/spec/v1\n", "no text"),
        (b"x" * (2 * 1024 * 1024 + 1), "larger than the limit"),
    ],
)
async def test_files_without_usable_text(azure: FakeAzure, content: bytes, message: str) -> None:
    azure.overrides["/items"] = lambda _: httpx.Response(200, content=content)
    with pytest.raises(ConnectorContentError, match=message):
        await load(azure, README)


async def test_a_sign_in_page_is_no_file(azure: FakeAzure) -> None:
    azure.overrides["/items"] = lambda _: httpx.Response(200, html="<html>")
    with pytest.raises(ConnectorProviderUnavailableError, match="web page"):
        await load(azure, README)


async def test_a_repository_without_a_branch_has_no_file(azure: FakeAzure) -> None:
    del azure.repos[P1][0]["defaultBranch"]
    with pytest.raises(ConnectorContentError, match="no files"):
        await load(azure, README)
