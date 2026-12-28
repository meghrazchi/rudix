"""GitBook connector: who can read, settings, and what goes wrong on the way."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.gitbook.access import is_public_site, open_spaces
from app.domains.connectors.providers.gitbook.normalizer import app_url, page_text, title_of
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_gitbook_support import (
    Fake,
    credential,
    delta,
    full,
    member,
    page,
    role,
    space,
)

SITE = {
    "id": "w",
    "published": True,
    "visibility": "public",
    "permissions": {"admin": True},
}


def opened(fake: Fake, **site: Any) -> Fake:
    fake.sites = [{**SITE, **site}, {"id": "bad id", "published": True, "visibility": "public"}]
    fake.site_spaces = {"w": [{"draft": False, "space": {"id": "s1"}}]}
    return fake


async def test_readers_are_active_members_with_a_role() -> None:
    fake = Fake()
    fake.members += [{"disabled": False}, member("cat"), {"user": {"id": "noflag"}}]
    fake.members.append({"disabled": False, "user": {"id": "dan", "email": "no address"}})
    fake.roles["s1"] = [
        role("ann", "admin"),
        role("off"),
        role("noflag"),
        role("stranger"),
        role("cat", "nothing"),
        role("dan"),
        {"permission": "read"},
        {"permission": "read", "user": {}},
    ]
    items, _ = await full(fake)
    access = items["s1:p1"].access
    assert access.mode is ItemAccessMode.restricted
    assert [(r.provider_id, r.email) for r in access.readers] == [
        ("ann", "ann@example.test"),
        ("dan", None),
    ]


async def test_a_public_site_opens_its_space_but_not_conditional_pages() -> None:
    fake = opened(Fake())
    fake.trees["s1"] = [page("p1"), page("p2", condition="x", pages=[page("p3")])]
    items, _ = await full(fake)
    assert items["s1:p1"].access.mode is ItemAccessMode.public_in_source
    for key in ("s1:p2", "s1:p3"):
        assert [r.provider_id for r in items[key].access.readers] == ["ann"]


@pytest.mark.parametrize(
    "site",
    [
        {"visibility": "unlisted"},
        {"visibility": "share-link"},
        {"visibility": "visitor-auth"},
        {"visibility": None},
        {"published": False},
        {"adaptiveContent": {"enabled": True}},
        {"adaptiveContent": {}},
        {"adaptiveContent": "on"},
        # GitBook leaves the setting out for an account that does not manage the site.
        {"permissions": {"admin": False, "viewAdaptiveSchema": False}},
        {"permissions": None},
    ],
)
def test_only_a_published_public_site_is_open(site: dict[str, Any]) -> None:
    assert not is_public_site({**SITE, **site})
    assert is_public_site({**SITE, "adaptiveContent": {"enabled": False}, "permissions": None})
    assert is_public_site({**SITE, "permissions": {"viewAdaptiveSchema": True}})


@pytest.mark.parametrize(
    "entry",
    [{"draft": True}, {}, {"draft": False, "hidden": True}, {"draft": False, "condition": "x"}],
)
def test_draft_hidden_and_conditional_site_spaces_are_not_open(entry: dict[str, Any]) -> None:
    rows = [{"space": {"id": "s1"}, **entry}, {"draft": False}, "nonsense"]
    assert open_spaces({"type": "siteSpaces", "structure": rows}) == set()


ENTRY = {"draft": False, "space": {"id": "s1"}}
SECTION = {"object": "site-section", "draft": False, "siteSpaces": [ENTRY]}
GROUP = {"object": "site-section-group", "draft": False, "children": [SECTION]}


@pytest.mark.parametrize(
    "node",
    [
        {**SECTION, "condition": "x"},
        {**SECTION, "condition": {}},
        {**SECTION, "draft": True},
        {**SECTION, "draft": None},
        {**SECTION, "hidden": True},
        {**SECTION, "siteSpaces": None},
        {**SECTION, "object": "something-new"},
        {**GROUP, "condition": "x"},
        {**GROUP, "draft": True},
        {**GROUP, "children": None},
        # The group above, and its condition, is not in the answer.
        {**SECTION, "sectionGroup": "grp"},
        {**GROUP, "sectionGroup": "grp"},
        {**GROUP, "children": [{**SECTION, "condition": "x"}]},
        {**GROUP, "children": [{**GROUP, "condition": "x"}]},
        "nonsense",
        {**SECTION, "siteSpaces": ["nonsense"]},
    ],
)
def test_a_section_with_a_condition_or_unread_opens_nothing(node: Any) -> None:
    assert open_spaces({"type": "sections", "structure": [node]}) == set()


@pytest.mark.parametrize(
    "structure",
    [
        {"type": "sections", "structure": [SECTION]},
        {"type": "sections", "structure": [{**SECTION, "condition": ""}]},
        {"type": "sections", "structure": [GROUP]},
        {
            "type": "sections",
            "structure": [{**GROUP, "children": [{**SECTION, "sectionGroup": "grp"}]}],
        },
        {"type": "sections", "structure": [{**GROUP, "children": [GROUP]}]},
        {"type": "siteSpaces", "structure": [ENTRY]},
    ],
)
def test_plain_sections_stay_public(structure: dict[str, Any]) -> None:
    assert open_spaces(structure) == {"s1"}


@pytest.mark.parametrize(
    "structure",
    [
        {},
        {"type": "new", "structure": [SECTION]},
        {"type": "siteSpaces", "structure": [{**ENTRY, "section": "sec"}]},
    ],
)
def test_a_structure_that_is_not_understood_opens_nothing(structure: dict[str, Any]) -> None:
    assert open_spaces(structure) == set()


async def test_a_conditional_section_leaves_the_readers_of_the_space() -> None:
    fake = opened(Fake())
    fake.structures["w"] = {"type": "sections", "structure": [{**SECTION, "condition": "x"}]}
    items, _ = await full(fake)
    assert [r.provider_id for r in items["s1:p1"].access.readers] == ["ann"]
    fake.structures["w"] = {"type": "sections", "structure": [SECTION]}
    items, _ = await full(fake)
    assert items["s1:p1"].access.mode is ItemAccessMode.public_in_source


@pytest.mark.parametrize("path", ["/orgs/o1/sites", "/orgs/o1/sites/w/structure"])
async def test_sites_that_cannot_be_read_open_nothing(path: str) -> None:
    fake = opened(Fake())
    fake.fail[path] = 403
    items, _ = await full(fake)
    assert items["s1:p1"].access.mode is ItemAccessMode.restricted


async def test_unreadable_permissions_are_unknown() -> None:
    fake = Fake()
    fake.fail["/spaces/s1/permissions/aggregate"] = 403
    items, _ = await full(fake)
    assert items["s1:p1"].access.mode is ItemAccessMode.unknown


@pytest.mark.parametrize("status", [403, 404])
async def test_members_that_are_refused_close_the_pages_and_do_not_stop_the_run(
    status: int,
) -> None:
    fake = Fake()
    _, cursor = await full(fake)
    fake.fail["/orgs/o1/members"] = status
    items, gone, _ = await delta(fake, cursor)
    assert not gone and len(items) == 2
    assert {item.access.mode for item in items.values()} == {ItemAccessMode.unknown}


async def test_a_removed_reader_arrives_with_the_next_delta() -> None:
    fake = Fake()
    fake.roles["s1"] = [role("ann"), role("bob")]
    first, cursor = await full(fake)
    fake.roles["s1"] = [role("ann")]
    items, gone, _ = await delta(fake, cursor)
    assert not gone
    assert [r.provider_id for r in items["s1:p1"].access.readers] == ["ann"]
    assert items["s1:p1"].content_hash == first["s1:p1"].content_hash


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorContentError),
        (400, ConnectorContentError),
        (429, ConnectorRateLimitError),
        (500, ConnectorProviderUnavailableError),
        (408, ConnectorProviderUnavailableError),
        (302, ConnectorProviderUnavailableError),
    ],
)
async def test_errors(status: int, error: type[Exception]) -> None:
    fake = Fake()
    fake.fail["/orgs/o1/spaces"] = status
    with pytest.raises(error):
        await full(fake)


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"retry-after": "7"}, 7),
        ({"x-ratelimit-reset": "1"}, 1),
        ({"x-ratelimit-reset": "99999999999"}, 3600),
        ({}, 60),
    ],
)
async def test_the_wait_of_a_limit(headers: dict[str, str], seconds: int) -> None:
    fake = Fake()
    fake.fail["/orgs"] = httpx.Response(429, headers=headers)
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(fake)
    assert caught.value.retry_after_seconds == seconds


async def test_the_reset_time_is_read_as_a_time() -> None:
    fake = Fake()
    reset = str(int(time.time()) + 120)
    fake.fail["/orgs"] = httpx.Response(429, headers={"x-ratelimit-reset": reset})
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full(fake)
    assert 110 <= caught.value.retry_after_seconds <= 120


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"items": "x"}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"items": [1]}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"items": [], "next": "x"}), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"items": [], "next": {}}), ConnectorProviderUnavailableError),
        (
            httpx.Response(200, json={"items": [], "next": {"page": "same"}}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(200, content=b"[" * 200_000), ConnectorContentError),
    ],
)
async def test_broken_answers(answer: httpx.Response, error: type[Exception]) -> None:
    fake = Fake()
    fake.fail["/orgs"] = answer
    with pytest.raises(error):
        await full(fake)


async def test_an_oversized_answer_and_a_dead_line(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()

    def dead(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    fake.handle = dead  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake)
    monkeypatch.setattr("app.domains.connectors.providers.gitbook.client.MAX_RESPONSE_BYTES", 5)
    with pytest.raises(ConnectorContentError, match="too large"):
        await full(Fake())


async def test_a_record_without_id_is_not_passed_over() -> None:
    fake = Fake()
    fake.spaces["x"] = {"title": "no id"}
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake)


@pytest.mark.parametrize(
    ("orgs", "wanted", "message"),
    [
        ([], "", "no organization"),
        ([{"id": "o1"}, {"id": "o2"}], "", "more than one"),
        ([{"id": "o1"}], "o2", "does not reach"),
        ([{"id": "o1"}], "../x", "not a GitBook ID"),
    ],
)
async def test_one_organization(orgs: list[dict[str, str]], wanted: str, message: str) -> None:
    fake = Fake()
    fake.orgs = orgs
    with pytest.raises(ConnectorPermissionError, match=message):
        await full(fake, credential(organization_id=wanted))


async def test_the_chosen_organization_is_read() -> None:
    fake = Fake()
    fake.orgs = [{"id": "o2"}, {"id": "o1"}]
    items, _ = await full(fake, credential(organization_id="o1"))
    assert len(items) == 2


@pytest.mark.parametrize(
    ("values", "error"),
    [
        ({"api_token": ""}, ConnectorAuthError),
        ({"sources": []}, ConnectorPermissionError),
        ({"sources": "space:s1"}, ConnectorPermissionError),
        ({"sources": ["s1"]}, ConnectorPermissionError),
        ({"sources": ["space:../x"]}, ConnectorPermissionError),
    ],
)
async def test_bad_settings(values: dict[str, Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        await full(Fake(), credential(**values))


def test_pure_text_and_address_rules() -> None:
    assert title_of({"title": "  a \n b "}, "x") == "a b"
    assert title_of({"title": 3}, "x") == "x"
    assert app_url({}) is None
    assert app_url({"urls": {"app": "http://app.gitbook.com/x"}}) is None
    assert app_url({"urls": {"app": "https://[bad"}}) is None
    assert page_text({"title": "T", "markdown": None}, "") == "T\n"
    broken = page_text({"title": "a\ud83d", "markdown": "b\x00c\ud83d"}, "")
    assert broken.encode("utf-8") == b"a?\n\nbc?\n"
    assert space("s1")["title"] == "Space s1"


async def test_odd_times_members_and_endless_lists(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()
    fake.members.append({"disabled": False, "user": {"id": "bad id"}})
    fake.trees["s1"] = [
        page("p1", updatedAt="yesterday"),
        page("p2", updatedAt="2026-01-02T03:04:05"),
    ]
    items, _ = await full(fake)
    assert items["s1:p1"].updated_at.year == 1970
    assert items["s1:p2"].updated_at.tzinfo is not None
    monkeypatch.setattr("app.domains.connectors.providers.gitbook.client.MAX_LIST_PAGES", 0)
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await full(Fake())
