"""Bitbucket connector: repositories that were closed and files that are refused."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_bitbucket_support import (
    KEY,
    REPO,
    WORKSPACE,
    FakeBitbucket,
    FakeRepo,
    credential,
    delta,
    entry,
    full,
    key,
    needs_full_pass,
    uuid,
)
from tests.test_connector_bitbucket_sync import EVERYTHING, ONLY_FILES, file, filled


@pytest.mark.parametrize("status", [403, 404])
async def test_a_closed_repository_is_left_out(status: int) -> None:
    other = FakeRepo(9, "acme/other")
    other.commit({"other.md": "x"})
    service = FakeBitbucket(filled(), other)
    both = credential(KEY, key(9))
    items, cursor = await full(service, both)
    assert set(items) == EVERYTHING | {f"file:{key(9)}:other.md"}
    service.answer(f"/2.0/repositories/{{{WORKSPACE}}}/{{{uuid(9)}}}", status)
    assert await needs_full_pass(service, both, cursor), "only that finds what to remove"
    items, cursor = await full(service, both)
    assert set(items) == EVERYTHING
    changes, cursor = await delta(service, both, cursor)
    assert None not in changes.values()
    service.overrides.clear()
    assert f"file:{key(9)}:other.md" in (await delta(service, both, cursor))[0]


async def test_without_any_open_repository_nothing_is_emptied() -> None:
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await full(FakeBitbucket(), credential(KEY, key(8), history_months=""))
    service = FakeBitbucket(filled())
    service.answer(REPO, 401)
    with pytest.raises(ConnectorAuthError):
        await full(service, credential(KEY, key(8)))


@pytest.mark.parametrize("status", [400, 403, 404, 451])
async def test_a_refused_file_stays_known(status: int) -> None:
    repo = FakeRepo()
    repo.commit({"a.md": "x", "b.md": "x"})
    service = FakeBitbucket(repo)
    before, cursor = await full(service, ONLY_FILES)
    repo.commit({"a.md": "x", "b.md": "y"})
    path = f"{REPO}/src/{repo.head}/b.md"

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("format") == "meta":
            return httpx.Response(200, json=entry("b.md"))
        return httpx.Response(status)

    service.overrides[path] = refuse
    changes, _ = await delta(service, ONLY_FILES, cursor)
    refused = changes[file("b.md")]
    assert refused is not None and refused.content_hash != before[file("b.md")].content_hash
    items, _ = await full(service, ONLY_FILES)
    assert set(items) == set(before)
    assert items[file("b.md")].content_hash == refused.content_hash, "the mark does not change"
    service.overrides[path] = lambda _: httpx.Response(503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(service, ONLY_FILES)
