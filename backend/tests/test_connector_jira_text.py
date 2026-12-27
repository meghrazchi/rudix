"""Jira connector: settings, query building, and issue text. No calls."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from app.domains.connectors.providers.jira.adf import MAX_DEPTH, adf_to_text, has_media
from app.domains.connectors.providers.jira.config import (
    approved_sites,
    build_jql,
    check_filter,
    chosen_projects,
    jql_time,
    read_settings,
)
from app.domains.connectors.providers.jira.normalizer import (
    MAX_ATTACHMENT_BYTES,
    ItemContext,
    issue_text,
    normalize_attachments,
    parse_time,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_jira_fake import (
    CLOUD,
    CONNECTION,
    CREDENTIAL,
    ORG,
    OTHER_CLOUD,
    OTHER_SITE,
    SITE,
    comment,
    doc,
    issue,
)

CONTEXT = ItemContext(UUID(ORG), UUID(CONNECTION), None, "https://acme.atlassian.net")


def test_site_comes_from_the_chosen_projects() -> None:
    sites = {"accessible_resources": [SITE, OTHER_SITE], "cloud_id": CLOUD}
    site, keys = chosen_projects({**sites, "project_keys": ["other.atlassian.net/xy", ""]})
    assert (site.cloud_id, site.url, keys) == (OTHER_CLOUD, OTHER_SITE["url"], ("XY",))
    # What the shared sign-in stored for the first site is not used as a guess.
    for keys_ in (["XY"], ["evil.example.com/XY"]):
        with pytest.raises(ConnectorContentError, match="not clear"):
            chosen_projects({**sites, "project_keys": keys_})
    with pytest.raises(ConnectorContentError, match="several Jira sites"):
        chosen_projects(
            {**sites, "project_keys": ["other.atlassian.net/XY", "acme.atlassian.net/ABC"]}
        )


@pytest.mark.parametrize(
    "resources",
    [
        None,
        [],
        ["x"],
        [{**SITE, "scopes": ["read:confluence-user"]}],
        [{**SITE, "scopes": None}],
        [{**SITE, "id": "../../evil"}],
        [{**SITE, "url": "http://acme.atlassian.net"}],
        [{**SITE, "url": "https://"}],
        [{**SITE, "url": "https://[bad"}],
    ],
)
def test_no_usable_site_needs_a_new_sign_in(resources: Any) -> None:
    with pytest.raises(ConnectorAuthError):
        approved_sites({"accessible_resources": resources})


def test_same_site_for_another_product_is_not_a_second_site() -> None:
    wiki = {**OTHER_SITE, "scopes": ["read:confluence-user"]}
    assert [s.cloud_id for s in approved_sites({"accessible_resources": [wiki, SITE]})] == [CLOUD]


@pytest.mark.parametrize(
    "bad",
    [
        {"project_keys": []},
        {"project_keys": None},
        {"project_keys": "ABC"},
        {"project_keys": [" "]},
        {"project_keys": ["A) OR (project = B"]},
        {"project_keys": [f"P{n}" for n in range(51)]},
        {"history_months": 0},
        {"history_months": 121},
        {"history_months": True},
        {"history_months": "3"},
    ],
)
def test_bad_settings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ConnectorContentError):
        read_settings({**CREDENTIAL, **bad}, None)


def test_settings_defaults() -> None:
    settings = read_settings({**CREDENTIAL, "project_keys": ["b1", "ABC", "abc"]}, None)
    assert settings.project_keys == ("ABC", "B1")
    assert (settings.history_months, settings.include_attachments) == (12, False)
    assert read_settings({**CREDENTIAL, "history_months": 3}, None).history_months == 3


@pytest.mark.parametrize(
    "text",
    [
        "x = 1) OR (project = SECRET",
        "x = 1)",
        "(x = 1",
        'summary ~ "open',
        "summary ~ 'open",
        'x = "\\"',
        "x = a\\)",
        "x = 1 order  BY key",
        "x = 1\nOR y = 2",
        "x" * 2001,
    ],
)
def test_filter_cannot_leave_its_brackets(text: str) -> None:
    with pytest.raises(ConnectorContentError, match="Jira search"):
        check_filter(text)


def test_good_filters_pass() -> None:
    for text in (
        "",
        "(a = 1 OR b = 2) AND c in (1, 2)",
        'summary ~ ") OR (order by \\" x" AND a = 1',
        "s ~ 'it\"s ('",
    ):
        assert check_filter(text) == text


def test_query_joins_windows() -> None:
    query = build_jql({"2026-01-01 00:00": ["11", "10"]}, "a = 1 OR b = 2")
    assert query == (
        '((project in (10, 11) AND updated >= "2026-01-01 00:00")) AND (a = 1 OR b = 2)'
        " ORDER BY created ASC, key ASC"
    )


@pytest.mark.parametrize(
    ("moment", "zone", "literal"),
    [
        ("2026-06-01T12:00:59+00:00", "UTC", "2026-06-01 12:00"),
        ("2026-06-01T12:00:00+00:00", "America/New_York", "2026-06-01 08:00"),
        ("2026-06-01T12:00:00+00:00", "Asia/Tokyo", "2026-06-01 21:00"),
        ("2026-06-01T12:00:00+00:00", None, "2026-06-01 00:00"),
        ("2026-06-01T12:00:00+00:00", "Not/AZone", "2026-06-01 00:00"),
        ("2026-06-01T12:00:00+00:00", "../etc", "2026-06-01 00:00"),
        # 01:30 exists twice in Berlin's autumn night at 02:30; the hour before is unique.
        ("2026-10-25T00:30:00+00:00", "Europe/Berlin", "2026-10-25 01:30"),
        ("2026-10-25T01:30:00+00:00", "Europe/Berlin", "2026-10-25 01:30"),
    ],
)
def test_query_times_are_never_too_late(moment: str, zone: str | None, literal: str) -> None:
    assert jql_time(datetime.fromisoformat(moment), zone) == literal


def test_issue_text_layout() -> None:
    raw = issue(
        1,
        summary="Login\nfails",
        resolution={"name": "Fixed"},
        labels=["web", "auth"],
        components=[{"name": "UI"}, {}],
        fixVersions=[{"name": "2.0"}],
        parent={"key": "ABC-9"},
        issuelinks=[
            {"type": {"inward": "is blocked by"}, "inwardIssue": {"key": "ABC-3"}},
            {"type": {"outward": "blocks"}, "outwardIssue": {"key": "ABC-2"}},
            {"outwardIssue": {"key": "ABC-4"}},
        ],
    )
    comments = [
        comment(2, "Second", author=None),
        comment(1, "First"),
        comment(3, "Role only", visibility={"type": "role", "value": "Administrators"}),
        comment(4, "Internal note", jsdPublic=False),
    ]
    assert issue_text(raw, comments) == (
        "ABC-1: Login fails\n\n"
        "Key: ABC-1\nType: Bug\nStatus: In progress\nResolution: Fixed\nLabels: auth, web\n"
        "Components: UI\nFix versions: 2.0\nParent: ABC-9\n"
        "Links: blocks ABC-2; is blocked by ABC-3; relates to ABC-4\n\n"
        "Text 1\n\n"
        "Name ann (2026-05-01 10:01 UTC):\nFirst\n\n"
        "Unknown (2026-05-01 10:02 UTC):\nSecond\n"
    )
    assert issue_text(raw, comments[::-1]) == issue_text(raw, comments)


def test_times() -> None:
    assert parse_time("2026-05-01T10:00:00") == datetime(2026, 5, 1, 10, tzinfo=UTC)
    with pytest.raises(ConnectorProviderUnavailableError):
        parse_time(None)


def _file(number: int, name: str, mime: str = "", size: Any = 5) -> dict[str, Any]:
    return {
        "id": str(number),
        "filename": name,
        "mimeType": mime,
        "size": size,
        "created": "2026-05-01T09:00:00.000+0000",
    }


def test_only_supported_files_are_listed() -> None:
    raw = issue(
        1,
        attachment=[
            _file(1, "a.PDF", "application/octet-stream"),
            _file(2, "notes.md", "text/markdown"),
            _file(3, "", "text/plain; charset=utf-8"),
            _file(4, "shot.png", "image/png"),
            _file(5, "big.pdf", size=MAX_ATTACHMENT_BYTES + 1),
            _file(6, "empty.txt", size=0),
            _file(7, "nosize.txt", size=None),
            {**_file(8, "x.txt"), "id": "../8"},
        ],
    )
    items = normalize_attachments(raw, [], context=CONTEXT, access=ItemAccess.public())
    assert [(item.title, item.mime_type) for item in items] == [
        ("a.PDF", "application/pdf"),
        ("notes.md", "text/plain"),
        ("attachment-3.txt", "text/plain"),
    ]
    assert items[0].source_url == "https://acme.atlassian.net/browse/ABC-1"


def test_file_in_a_restricted_comment_closes_the_files() -> None:
    raw = issue(1, attachment=[_file(1, "a.pdf")])
    media = {"type": "doc", "content": [{"type": "mediaSingle", "content": [{"type": "media"}]}]}
    hidden = comment(1, "", body=media, visibility={"type": "group"})

    def access(*comments: dict[str, Any]) -> ItemAccess | None:
        return normalize_attachments(raw, comments, context=CONTEXT, access=ItemAccess.public())[
            0
        ].access

    assert access(hidden) == ItemAccess.unknown()
    assert access({**hidden, "visibility": None}) == ItemAccess.public()
    assert access({**hidden, "body": doc("text")}) == ItemAccess.public()


def _node(kind: str, *content: Any, **attrs: Any) -> dict[str, Any]:
    return {"type": kind, "content": list(content), "attrs": attrs}


def _words(text: str) -> dict[str, Any]:
    return _node("paragraph", {"type": "text", "text": text})


def test_document_to_text() -> None:
    link = {"type": "text", "text": "guide", "marks": [{"attrs": {"href": "https://x.example"}}]}
    same = {"type": "text", "text": "https://y.example"}
    same["marks"] = [{"type": "strong"}, {"attrs": {"href": "https://y.example"}}]  # type: ignore[assignment]
    value = _node(
        "doc",
        _node("heading", {"type": "text", "text": "Steps"}, level=2),
        _node(
            "paragraph",
            _node("mention", text="@Ann"),
            {"type": "text", "text": " read "},
            link,
            {"type": "hardBreak"},
            same,
            _node("emoji", shortName=":ok:"),
            _node("status", text="OPEN"),
            _node("date", timestamp="1767225600000"),
            _node("date", timestamp="soon"),
            _node("inlineCard", url="https://z.example"),
            _node("mediaInline", alt="shot.png"),
        ),
        _node(
            "orderedList",
            _node("listItem", _words("one"), _node("bulletList", _node("listItem", _words("a")))),
            _node("listItem", _words("two")),
        ),
        _node(
            "taskList",
            _node("taskItem", {"type": "text", "text": "do"}),
            _node("taskList", _node("taskItem", {"type": "text", "text": "sub"})),
        ),
        _node(
            "table",
            _node("tableRow", _node("tableHeader", _words("H")), _node("tableHeader", _words("I"))),
            _node("tableRow", _node("tableCell", _words("1"), _words("2")), _node("tableCell")),
        ),
        _node("expand", _words("inside"), title="More"),
        _node("rule"),
        "garbage",
    )
    assert adf_to_text(value) == (
        "Steps\n\n"
        "@Ann read guide (https://x.example)\nhttps://y.example:ok:OPEN2026-01-01"
        "https://z.exampleshot.png\n\n"
        "1. one\n  - a\n2. two\n\n"
        "- do\n  - sub\n\n"
        "H | I\n1 2 | \n\n"
        "More\n\ninside"
    )


def test_odd_documents() -> None:
    assert adf_to_text("plain") == "plain"
    assert adf_to_text(None) == ""
    assert adf_to_text({"type": "doc", "content": "x"}) == ""
    deep = _words("bottom")
    for _ in range(MAX_DEPTH + 5):
        deep = _node("blockquote", deep, _words("side"))
    assert "bottom" not in adf_to_text(deep)
    assert has_media(deep)  # too deep to check, so it counts as a file
    assert not has_media(doc("text"))
