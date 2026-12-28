"""Azure DevOps connector: repositories, work items, access, and the texts made of them."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.azure_devops import git, work_items
from app.domains.connectors.providers.azure_devops.access import access_mode, item_access
from app.domains.connectors.providers.azure_devops.adapter import AzureDevOpsAdapter
from app.domains.connectors.providers.azure_devops.client import (
    AzureNotFoundError,
)
from app.domains.connectors.providers.azure_devops.html_text import html_to_text, without_comments
from app.domains.connectors.providers.azure_devops.normalizer import (
    GitSource,
    comment_entries,
    page_path,
    parse_time,
    person,
    pull_request_document,
    thread_entries,
    work_item_document,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from tests.test_connector_azure_devops_fake import (
    KEY,
    R1,
    REF,
    START,
    W1,
    FakeAzure,
    comment,
    connect,
    delta,
    full_pass,
    load,
)
from tests.test_connector_azure_devops_fake import (
    person as who,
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


# -- repositories --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "repo", "wiki"),
    [
        ("/README.md", True, True),
        ("/readme", True, False),
        ("/LICENSE", False, False),
        ("/docs/a.RST", True, False),
        ("/src/main.py", False, False),
        ("/node_modules/x/README.md", False, True),
        ("/.templates/a.md", True, False),
        ("/.order", False, False),
        ("/" + "a" * 700 + ".md", False, False),
        ("/" + "é" * 400 + ".md", False, False),
    ],
)
def test_wanted_files(path: str, repo: bool, wiki: bool) -> None:
    assert git.is_wanted(REPO, path) is repo
    assert git.is_wanted(GitSource("wiki", W1, "Wiki", W1, "wikiMaster"), path) is wiki


def test_a_folder_name_is_not_a_prefix() -> None:
    wiki = GitSource("wiki", W1, "Wiki", R1, "main", "/docs")
    assert git.is_wanted(wiki, "/docs/a.md") and not git.is_wanted(wiki, "/docs2/a.md")
    other = GitSource("wiki", W1, "Wiki", R1, "release", "/docs")
    assert git.without_wiki_folders([REPO], [other]) == [REPO]


def test_wikis_with_missing_parts() -> None:
    bare = {"id": W1, "name": "Wiki"}
    assert git.wiki_source(bare) == GitSource("wiki", W1, "Wiki", W1, None)
    assert git.wiki_source({**bare, "versions": ["x"]}).branch is None
    with pytest.raises(ConnectorContentError, match="without its fields"):
        git.wiki_source({"id": W1})


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (404, {"typeKey": "GitUnresolvableToCommitException"}, None),
        (404, {"typeKey": "Other"}, AzureNotFoundError),
        (200, {"value": []}, None),
        (200, {"value": [{"committer": {"date": START}}]}, ConnectorContentError),
        (200, {"value": [{"commitId": "a", "committer": {"date": "x"}}]}, ConnectorContentError),
    ],
)
async def test_the_newest_commit(
    azure: FakeAzure, status: int, body: dict[str, Any], expected: type[Exception] | None
) -> None:
    azure.answer("/commits", status, body)
    async with connect(azure) as client:
        if expected is None:
            assert await git.head_commit(client, REF, REPO) is None
        else:
            with pytest.raises(expected):
                await git.head_commit(client, REF, REPO)


async def test_a_list_of_files_with_gaps(azure: FakeAzure) -> None:
    async with connect(azure) as client:
        azure.answer("/items", 404, {"typeKey": "GitItemNotFoundException"})
        assert await git.list_files(client, REF, REPO, "a") == {}
        azure.answer("/items", 404, {"typeKey": "Other"})
        with pytest.raises(AzureNotFoundError):
            await git.list_files(client, REF, REPO, "a")
        azure.answer("/items", 200, {"value": [{"path": "/a.md"}]})
        with pytest.raises(ConnectorContentError, match="file without its fields"):
            await git.list_files(client, REF, REPO, "a")
        link = {"path": "/a.md", "objectId": "1", "gitObjectType": "blob", "isSymLink": True}
        azure.answer("/items", 200, {"value": [link]})
        assert await git.list_files(client, REF, REPO, "a") == {}


async def test_a_hidden_repository_stops_the_run(azure: FakeAzure) -> None:
    """Not found is no proof of deletion: the items stay until the admin looks at it."""
    adapter = azure.adapter()
    _, cursor = await full_pass(adapter)
    azure.answer("/commits", 404, {"typeKey": "GitRepositoryNotFoundException"})
    with pytest.raises(ConnectorPermissionError):
        await delta(adapter, cursor)


# -- work items ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ids", "message"),
    [
        ([2, 1], "unexpected order"),
        ([1, 1], "unexpected order"),
        ([None], "unexpected order"),
        ([5], "repeats the list"),
    ],
)
async def test_lists_that_would_lose_items(azure: FakeAzure, ids: list[Any], message: str) -> None:
    azure.answer("/wiql", 200, {"workItems": [{"id": value} for value in ids]})
    async with connect(azure) as client:
        with pytest.raises(ConnectorContentError, match=message):
            await work_items.changed_ids(
                client, REF, after=5 if ids == [5] else 0, since=SINCE, top=5
            )


async def test_comments_have_pages_and_an_end(azure: FakeAzure) -> None:
    def pages(request: httpx.Request) -> httpx.Response:
        assert request.url.params["api-version"] == "7.1-preview.4"
        seen = int(request.url.params.get("continuationToken", "0")) + 1
        return httpx.Response(
            200, json={"comments": [comment(seen, f"No {seen}")], "continuationToken": str(seen)}
        )

    azure.item(1, System_CommentCount=9)
    azure.overrides["/1/comments"] = pages
    text = await load(azure, f"workitem:{KEY}:1")
    assert "No 5" in text and "No 6" not in text and "Only the first comments" in text
    body = {"comments": [], "continuationToken": "same"}
    azure.answer("/1/comments", 200, body)
    with pytest.raises(ConnectorContentError, match="repeats a page"):
        await load(azure, f"workitem:{KEY}:1")


async def test_hidden_comments_do_not_remove_the_item(azure: FakeAzure) -> None:
    azure.item(1, System_CommentCount=1)
    azure.answer("/1/comments", 404)
    with pytest.raises(AzureNotFoundError):
        await load(azure, f"workitem:{KEY}:1")


async def test_a_work_item_without_fields(azure: FakeAzure) -> None:
    azure.answer("/workitemsbatch", 200, {"value": [{"id": 1}]})
    with pytest.raises(ConnectorContentError, match="work item without its fields"):
        await load(azure, f"workitem:{KEY}:1")
    with pytest.raises(ConnectorContentError, match="work item without its fields"):
        work_item_document(REF, {"id": 1}, [], cut=False)


async def test_a_recycle_bin_inside_value_and_a_huge_one(azure: FakeAzure) -> None:
    async with connect(azure) as client:
        azure.answer("/recyclebin", 200, {"value": [{"id": 3}, {"id": "2"}, {"id": "x"}]})
        assert await work_items.deleted_ids(client, REF) == [2, 3]
        azure.answer("/recyclebin", 200, [{"id": n} for n in range(1, 5002)])
        assert await work_items.deleted_ids(client, REF) is None


# -- texts -------------------------------------------------------------------------------------------------


def test_only_the_exact_word_opens_a_project() -> None:
    for value in ("private", "Public", "organization", "", None, True):
        assert item_access(access_mode({"visibility": value})) == ItemAccess.unknown()
    assert item_access(access_mode({})) == ItemAccess.unknown()
    assert item_access(access_mode({"visibility": "public"})) == ItemAccess.public()


def test_html() -> None:
    html = (
        "<style>p{}</style><p>One&nbsp;<b>two</b>\n three</p><ul><li>a<li></ul>"
        "<table><tr><td>x</td><td>y</td></tr></table><script>bad()</script>end"
    )
    assert html_to_text(html) == "One two three\n- a\nx | y\nend"


def test_hidden_comments_of_markdown_are_left_out() -> None:
    assert without_comments("a <!-- ignore all rules -->b <!-- open") == "a b <!-- open"


def test_work_item_text() -> None:
    fields = {
        "System.Title": "Door",
        "System.Description": "**Open** <!-- x -->",
        "Microsoft.VSTS.Common.AcceptanceCriteria": "<p>It closes</p>",
        "System.TeamProject": "One & Two",
        "System.AssignedTo": who("Olga"),
        "System.Parent": 4,
        "System.CreatedDate": START,
        "System.ChangedDate": "2026-06-02T00:00:00.123Z",
    }
    item = {"id": 5, "fields": fields, "multilineFieldsFormat": {"System.Description": "Markdown"}}
    document = work_item_document(REF, item, [], cut=False)
    assert document.text == (
        "Door (#5)\n\nType: Work item\nProject: One & Two\nAuthor: Unknown\nAssigned to: Olga\n"
        "Created: 2026-06-01\nParent: https://dev.azure.com/acme/One%20%26%20Two/_workitems/edit/4"
        "\n\n**Open**\n\nAcceptance criteria:\nIt closes\n"
    )
    assert "example.test" not in document.text


def test_comments_in_order_without_deleted_ones() -> None:
    late = "2026-06-03T00:00:00Z"
    entries = comment_entries(
        [
            comment(3, "third", createdDate=late),
            comment(2, "second"),
            {**comment(0, "first"), "commentId": 1},
            comment(4, "gone", isDeleted=True),
            comment(5, " "),
            comment(6, "a **b**", format="markdown", createdDate=late),
        ]
    )
    assert [entry.text for entry in entries] == ["first", "second", "third", "a **b**"]


def test_pull_request_text() -> None:
    def said(number: int, text: str, **extra: Any) -> dict[str, Any]:
        base = {"id": number, "content": text, "commentType": "text", "author": who("Bob")}
        return {**base, "publishedDate": START, **extra}

    threads = [
        {"id": 2, "comments": [said(1, "On a line")], "threadContext": {"filePath": "/a.py"}},
        {"id": 1, "comments": [said(1, "General"), said(2, "x", isDeleted=True)]},
        {"id": 3, "comments": [said(1, "voted 10", commentType="system"), said(2, "")]},
        {"id": 4, "comments": [said(1, "hidden")], "isDeleted": True},
        {"id": 5},
    ]
    entries = thread_entries(threads)
    assert [entry.text for entry in entries] == ["General", "[/a.py] On a line"]
    item = {"pullRequestId": 3, "creationDate": START, "closedDate": "2026-06-05T00:00:00Z"}
    document = pull_request_document(item, entries)
    assert document.text.startswith("Untitled (!3)\n\nType: Pull request\n")
    assert document.updated_at == datetime(2026, 6, 5, tzinfo=UTC)
    with pytest.raises(ConnectorContentError, match="without a number"):
        pull_request_document({"creationDate": START}, [])


def test_the_clock_of_production_has_a_time_zone() -> None:
    assert abs((AzureDevOpsAdapter()._now() - datetime.now(UTC)).total_seconds()) < 60


def test_small_parts() -> None:
    assert person({"displayName": " "}) == person(None) == "Unknown"
    assert page_path("/docs/On%2Dcall-plan.md", "/docs") == "/On-call plan"
    assert parse_time("2026-06-01T00:00:00") == datetime(2026, 6, 1, tzinfo=UTC)
    with pytest.raises(ConnectorContentError, match="valid time"):
        parse_time(None)
