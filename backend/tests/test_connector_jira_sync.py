"""Jira connector: full pass, delta, paging, errors, files, and project discovery."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.jira import adapter as adapter_module
from app.domains.connectors.providers.jira import client as client_module
from app.domains.connectors.providers.jira.client import JiraClient, JiraNotFoundError
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    SourcePage,
)
from app.models.enums import ExternalItemType
from tests.test_connector_jira_fake import (
    CLOUD,
    CONNECTION,
    CREDENTIAL,
    ORG,
    OTHER_CLOUD,
    OTHER_SITE,
    SITE,
    FakeJira,
    call,
    comment,
    delta,
    full_pass,
    holder,
    issue,
)


@pytest.fixture
def jira() -> FakeJira:
    fake = FakeJira()
    fake.issues = [issue(number) for number in range(1, 6)]
    return fake


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    now = [datetime(2026, 6, 1, 12, 0, tzinfo=UTC)]
    monkeypatch.setattr(adapter_module, "_now", lambda: now[0])
    return now


async def _download(jira: FakeJira, item_id: str, mime: str | None = None) -> Any:
    return await jira.adapter.download_file_content(
        provider_item_id=item_id, mime_type=mime, decrypted_credential=CREDENTIAL
    )


async def test_contract_suite(jira: FakeJira) -> None:
    await run_adapter_contract_suite(
        jira.adapter, organization_id=ORG, connection_id=CONNECTION, credential=CREDENTIAL
    )


async def test_full_pass_reads_every_page_and_leaves_a_cursor_for_the_delta(
    jira: FakeJira, clock: list[datetime]
) -> None:
    items, cursor = await full_pass(jira)
    assert [item.provider_item_id for item in items] == [f"issue:{n}" for n in range(1001, 1006)]
    assert set(jira.queries) == {
        '((project in (10) AND updated >= "2025-06-01 12:00")) ORDER BY created ASC, key ASC'
    }
    assert cursor["started_at"] == clock[0].isoformat()

    clock[0] = datetime(2026, 6, 1, 13, 0, tzinfo=UTC)
    _, following = await delta(jira, cursor)
    assert '(project in (10) AND updated >= "2026-06-01 11:45")' in jira.queries[-1]
    clock[0] = datetime(2026, 6, 1, 14, 0, tzinfo=UTC)
    await delta(jira, following)
    assert 'updated >= "2026-06-01 12:45"' in jira.queries[-1]


async def test_one_page_full_pass_still_leaves_a_cursor() -> None:
    fake = FakeJira()
    items, cursor = await full_pass(fake)
    assert items == []
    assert cursor["projects"].keys() == {"10"}


async def test_repeat_gives_same_hashes_and_edits_change_only_their_issue(jira: FakeJira) -> None:
    before, cursor = await full_pass(jira)
    again, cursor = await delta(jira, cursor)
    assert [i.content_hash for i in again] == [i.content_hash for i in before]

    changed = jira.issues[0]["fields"]
    changed["status"] = {"name": "Blocked", "statusCategory": {"key": "indeterminate"}}
    changed |= {"assignee": None, "priority": {"name": "High"}, "updated": "2026-05-03T09:00:00Z"}
    jira.issues[1] = issue(2, comments=[comment(1, "New fact")])
    del jira.issues[4]
    after, _ = await delta(jira, cursor)
    assert after[0].content_hash == before[0].content_hash
    assert after[0].metadata["status"] == "Blocked"
    assert after[1].content_hash != before[1].content_hash
    # The deleted issue is missing from the next full pass, which removes it.
    assert len((await full_pass(jira))[0]) == 4


async def test_permission_change_reads_the_project_again(
    jira: FakeJira, clock: list[datetime]
) -> None:
    _, cursor = await full_pass(jira)
    jira.groups["g1"] = []  # members alone are read by fetch_group_members
    _, cursor = await delta(jira, cursor)
    assert "2025-06-01" not in jira.queries[-1]
    jira.browse = [holder("reporter")]
    items, cursor = await delta(jira, cursor)
    assert '(project in (10) AND updated >= "2025-06-01 12:00")' in jira.queries[-1]
    assert {r.provider_id for item in items for r in item.access.readers} == {"rita"}
    await delta(jira, cursor)
    assert "2025-06-01" not in jira.queries[-1]


async def test_changed_settings_ask_for_a_full_pass(jira: FakeJira) -> None:
    _, cursor = await full_pass(jira)
    jira.requests.clear()
    changed = {**CREDENTIAL, "jql_filter": "labels = a OR labels = b"}
    for old in (cursor, {**cursor, "phase": "delta"}, {**cursor, "v": 0}, {"token": "x"}):
        page = await jira.adapter.delta_sync(**call(old, changed))
        assert (page.items, page.full_pass_needed) == ([], True)
    assert jira.requests == []
    await full_pass(jira, changed)
    assert ") AND (labels = a OR labels = b) ORDER BY" in jira.queries[-1]


async def test_settings_changed_between_pages_stop_the_run(jira: FakeJira) -> None:
    first = await jira.adapter.list_items(**call({}))
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await jira.adapter.list_items(
            **call(first.next_cursor or {}, {**CREDENTIAL, "history_months": 1})
        )


async def test_one_source_can_be_synced_alone(jira: FakeJira) -> None:
    jira.projects["XY"] = {"id": "11", "key": "XY", "simplified": False}
    arguments = {**call({}), "provider_source_id": "xy", "external_source_id": ORG}
    page = await jira.adapter.list_items(**arguments)
    assert page.next_cursor is not None
    assert page.next_cursor["projects"].keys() == {"11"}
    jira.issues = [issue(1, project=11, key="XY")]
    page = await jira.adapter.list_items(**{**arguments, "cursor": page.next_cursor})
    assert str(page.items[0].external_source_id) == ORG


async def test_issue_of_another_project_stops_the_sync(jira: FakeJira) -> None:
    jira.issues[1] = issue(9, project=66, key="SECRET")
    with pytest.raises(ConnectorPermissionError, match="another project"):
        await full_pass(jira)


async def test_missing_project_stops_the_sync(jira: FakeJira) -> None:
    with pytest.raises(ConnectorContentError, match="GONE was not found"):
        await full_pass(jira, {**CREDENTIAL, "project_keys": ["ABC", "GONE"]})
    jira.projects["ABC"]["id"] = None
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(jira)


@pytest.mark.parametrize("circle", [1, 2, 3, 7])
async def test_repeated_page_token_is_an_error(jira: FakeJira, circle: int) -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        number = min(jira.calls("search/jql"), 3) if circle == 1 else jira.calls("search/jql")
        token = f"t{number % circle}" if number > 2 else f"start{number}"
        return httpx.Response(200, json={"issues": [], "nextPageToken": token})

    jira.answers["search/jql"] = answer
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await full_pass(jira)
    assert jira.calls("search/jql") < 40


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"issues": ["x"]},
        {"issues": [], "isLast": False},
        {"issues": [], "nextPageToken": ""},
        {"issues": [], "nextPageToken": 5},
        {"issues": [], "isLast": True, "warnings": ["cut off"]},
        {"issues": [{"id": "1", "key": "ABC-1"}]},
        {"issues": [{**issue(1), "id": "x"}]},
        {"issues": [issue(1, updated=None)]},
        [],
    ],
)
async def test_incomplete_page_is_an_error(jira: FakeJira, answer: Any) -> None:
    jira.reply("search/jql", answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(jira)


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (401, "", ConnectorAuthError),
        (401, '{"message":"Unauthorized; scope does not match"}', ConnectorPermissionError),
        (403, "", ConnectorPermissionError),
        (404, "", JiraNotFoundError),
        (400, "", ConnectorContentError),
        (302, "", ConnectorContentError),
        (429, "", ConnectorRateLimitError),
        (503, "", ConnectorProviderUnavailableError),
        (200, "<html>", ConnectorProviderUnavailableError),
    ],
)
async def test_errors(jira: FakeJira, status: int, body: str, error: type[Exception]) -> None:
    headers = {"Retry-After": "77", "Location": "https://evil.example.com/"}
    jira.answers["search/jql"] = lambda _: httpx.Response(status, text=body, headers=headers)
    with pytest.raises(error) as caught:
        await full_pass(jira)
    assert getattr(caught.value, "retry_after_seconds", 77) == 77
    assert "placeholder" not in str(caught.value)


async def test_connection_error_and_missing_token(jira: FakeJira) -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    jira.answers["search/jql"] = fail
    with pytest.raises(ConnectorProviderUnavailableError, match="ReadTimeout"):
        await full_pass(jira)
    with pytest.raises(ConnectorAuthError):
        await full_pass(jira, {**CREDENTIAL, "access_token": None})


async def test_long_discussions_are_read_from_their_own_list(jira: FakeJira) -> None:
    comments = [comment(number, f"Reply {number}") for number in range(1, 251)]
    jira.issues = [issue(1, comments=comments)]
    jira.comments["1001"] = comments
    items, _ = await full_pass(jira)
    assert jira.calls("/comment") == 3
    content, name, mime = await _download(jira, "issue:1001")
    assert b"Reply 250" in content
    assert hash_text(content.decode()) == items[0].content_hash
    assert (name, mime) == ("issue-1001.txt", "text/plain")


@pytest.mark.parametrize("block", [None, {"comments": [], "total": 1}, {"comments": []}])
async def test_comments_left_out_of_the_search_are_read(jira: FakeJira, block: Any) -> None:
    jira.issues = [issue(1, comment=block)]
    jira.comments["1001"] = [comment(1, "Found")]
    assert (await full_pass(jira))[0][0].metadata["comment_count"] == 1


async def test_issue_deleted_during_the_pass_is_left_out(jira: FakeJira) -> None:
    jira.issues = [issue(1, comment=None), issue(2)]
    jira.fail("issue/1001/comment", 404)
    assert [item.title for item in (await full_pass(jira))[0]] == ["ABC-2: Issue 2"]


async def test_list_paging_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    jira = FakeJira()
    async with JiraClient(
        CLOUD, "placeholder", transport=httpx.MockTransport(jira.handle)
    ) as client:
        jira.reply("list", {"values": [{"a": 1}, "x"], "total": 2})
        assert await client.pages("list", key="values", size=5) == [{"a": 1}]
        jira.reply("list", {"values": [], "total": 2})
        assert await client.pages("list", key="values", size=5) == []
        monkeypatch.setattr(client_module, "MAX_PAGES", 3)
        for broken in (
            {"values": [], "isLast": False},
            {"values": [{}], "isLast": False},
            {"values": [{}]},
            {"total": 0},
        ):
            jira.reply("list", broken)
            with pytest.raises(ConnectorProviderUnavailableError):
                await client.pages("list", key="values", size=5)


async def test_attachments_are_optional_and_downloaded_from_the_api_host(jira: FakeJira) -> None:
    file = {"id": "501", "filename": "plan.pdf", "mimeType": "application/pdf", "size": 4}
    jira.issues = [issue(1, attachment=[{**file, "created": "2026-05-01T09:00:00.000+0000"}])]
    jira.files["501"] = b"%PDF"
    assert len((await full_pass(jira))[0]) == 1
    items, _ = await full_pass(jira, {**CREDENTIAL, "include_attachments": True})
    assert items[1].item_type is ExternalItemType.attachment
    assert items[1].provider_parent_id == items[0].provider_item_id == "issue:1001"
    assert items[1].access == items[0].access
    assert await _download(jira, "attachment:501", items[1].mime_type) == (
        b"%PDF",
        "attachment-501.pdf",
        "application/pdf",
    )


async def test_unsafe_downloads_are_refused(
    jira: FakeJira, monkeypatch: pytest.MonkeyPatch
) -> None:
    for item_id, mime in (
        ("attachment:501", "image/png"),
        ("attachment:../x", "text/plain"),
        ("issue:../x", "text/plain"),
        ("other", "text/plain"),
    ):
        assert await _download(jira, item_id, mime) is None
    assert jira.requests == []

    jira.fail("attachment/content/501", 303, Location="https://evil.example.com/file")
    with pytest.raises(ConnectorContentError, match="303"):
        await _download(jira, "attachment:501", "text/plain")
    assert len(jira.requests) == 1

    monkeypatch.setattr(adapter_module, "MAX_ATTACHMENT_BYTES", 10)
    jira.files["502"] = b"x" * 11
    with pytest.raises(ConnectorContentError, match="more data"):
        await _download(jira, "attachment:502", "text/plain")


async def test_projects_can_be_chosen_from_a_list(jira: FakeJira) -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path.split("/")[3], dict(request.url.params)))
        last = request.url.params["startAt"] != "0"
        values = [{"key": "XY"}] if last else [{"key": "ABC", "name": "Alphabet"}, {}, "x"]
        return httpx.Response(200, json={"values": values, "isLast": last})

    jira.answers["project/search"] = answer

    async def page(credential: dict[str, Any], **kwargs: Any) -> SourcePage:
        return await jira.adapter.discover_sources(decrypted_credential=credential, **kwargs)

    first = await page(CREDENTIAL, query=" alpha ", page_size=500)
    assert [(s.provider_source_id, s.name, s.url) for s in first.sources] == [
        ("acme.atlassian.net/ABC", "Alphabet (ABC)", "https://acme.atlassian.net/browse/ABC")
    ]
    assert (seen[0][1]["query"], seen[0][1]["maxResults"]) == ("alpha", "100")
    second = await page(CREDENTIAL, cursor=first.next_cursor)
    assert (seen[1][1]["startAt"], second.next_cursor) == ("3", None)

    # What the list gives is accepted as the setting.
    chosen = {**CREDENTIAL, "project_keys": [first.sources[0].provider_source_id]}
    await full_pass(jira, chosen)

    several = {**CREDENTIAL, "accessible_resources": [OTHER_SITE, SITE]}
    names, cursor, seen[:] = [], None, []
    while True:
        found = await page(several, cursor=cursor)
        names += [source.name for source in found.sources]
        cursor = found.next_cursor
        if cursor is None:
            break
    assert names[1:3] == ["XY (XY) - acme.atlassian.net", "Alphabet (ABC) - other.atlassian.net"]
    assert [cloud for cloud, _ in seen] == [CLOUD, CLOUD, OTHER_CLOUD, OTHER_CLOUD]

    jira.fail("project/search", 404)
    assert (await page(CREDENTIAL, query="none")).sources == []
    jira.reply("project/search", {"values": []})
    with pytest.raises(ConnectorProviderUnavailableError):
        await page(CREDENTIAL)
