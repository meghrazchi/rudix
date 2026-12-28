"""Which site and which spaces a Confluence connection reads, and the list to choose from."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.confluence.adapter import ConfluenceConnectorAdapter
from app.domains.connectors.providers.confluence.client import API_ROOT
from app.domains.connectors.providers.confluence.sites import (
    Choice,
    Site,
    approved_sites,
    host_of,
    read_choice,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
)

ONE, TWO = (f"{n}1111111-2222-3333-4444-555555555555" for n in (1, 2))
SCOPES = ["read:confluence-content.all"]


def resource(cloud_id: str, url: str, scopes: Any = SCOPES) -> dict[str, Any]:
    return {"id": cloud_id, "url": url, "scopes": scopes}


ACME = Site(ONE, "https://acme.atlassian.net")
BETA = Site(TWO, "https://beta.atlassian.net")
CREDENTIAL = {
    "access_token": "x",
    "connection_scope": "c1",
    "cloud_id": ONE,
    "site_url": ACME.url,
    "scopes": ["read:space:confluence"],
    "accessible_resources": [resource(TWO, f"{BETA.url}/"), resource(ONE, ACME.url)],
}


def test_only_approved_confluence_sites_count() -> None:
    assert approved_sites(CREDENTIAL) == [ACME, BETA]
    wrong = [
        "x",
        resource("no-id", ACME.url),
        resource(ONE, "http://acme.atlassian.net"),
        resource(ONE, "https://"),
        resource(ONE, ACME.url, ["read:jira-work"]),
        resource(ONE, ACME.url, None),
    ]
    for resources in (wrong, None):
        with pytest.raises(ConnectorAuthError):
            approved_sites({"accessible_resources": resources})
    assert host_of("https://[broken") == ""


def test_the_choice_names_the_site() -> None:
    assert read_choice(CREDENTIAL, ACME, None) == Choice(ACME, None)
    assert read_choice(CREDENTIAL, ACME, ["DOC"]) == Choice(ACME, ["DOC"])
    chosen = read_choice(CREDENTIAL, ACME, ["Beta.atlassian.net/DOC", "beta.atlassian.net/HR"])
    assert chosen == Choice(BETA, ["DOC", "HR"], names_site=True)
    mixed = read_choice(CREDENTIAL, ACME, ["OLD", "acme.atlassian.net/DOC"])
    assert mixed == Choice(ACME, ["OLD", "DOC"], names_site=True)


@pytest.mark.parametrize(
    "keys",
    [
        ["acme.atlassian.net/A", "beta.atlassian.net/B"],
        ["OLD", "beta.atlassian.net/B"],
        ["other.atlassian.net/A"],
        ["acme.atlassian.net/A/B"],
        ["acme.atlassian.net/"],
    ],
)
def test_an_unclear_choice_is_an_error(keys: list[str]) -> None:
    with pytest.raises(ConnectorContentError):
        read_choice(CREDENTIAL, ACME, keys)


# --- the list -------------------------------------------------------------------------------------


def space(key: str, name: str = "", kind: str = "global") -> dict[str, Any]:
    return {"key": key, "name": name, "type": kind}


class Spaces:
    def __init__(self, **by_site: list[list[dict[str, Any]]]) -> None:
        self.by_site = {ONE: by_site.get("one", [[]]), TWO: by_site.get("two", [[]])}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith(f"{API_ROOT}/") and request.url.path.endswith("/spaces")
        cloud_id = request.url.path.split("/")[3]
        asked = dict(request.url.params)
        self.calls.append((cloud_id, asked))
        pages, number = self.by_site[cloud_id], int(asked.get("cursor", 0))
        links = {"next": f"/wiki/api/v2/spaces?cursor={number + 1}"}
        more = links if number + 1 < len(pages) else {}
        return httpx.Response(200, json={"results": pages[number], "_links": more})


async def _list(spaces: Spaces, credential: dict[str, Any] | None = None, **ask: Any) -> Any:
    adapter = ConfluenceConnectorAdapter(transport=httpx.MockTransport(spaces))
    return await adapter.discover_sources(decrypted_credential=credential or CREDENTIAL, **ask)


async def test_spaces_of_all_sites_are_listed() -> None:
    spaces = Spaces(
        one=[[space("DOC", "Docs"), space("~ann", "Ann", "personal"), space("a/b"), space("")]],
        two=[[space("HR")]],
    )
    first = await _list(spaces, page_size=20)
    assert [(s.provider_source_id, s.name, s.url) for s in first.sources] == [
        (
            "acme.atlassian.net/DOC",
            "Docs (DOC) - acme.atlassian.net",
            "https://acme.atlassian.net/wiki/spaces/DOC",
        )
    ]
    second = await _list(spaces, cursor=first.next_cursor)
    assert [s.provider_source_id for s in second.sources] == ["beta.atlassian.net/HR"]
    assert second.next_cursor is None
    assert [asked["limit"] for _, asked in spaces.calls] == ["20", "50"]


async def test_a_search_looks_through_the_names() -> None:
    pages = [[space("AAA", "Other")] for _ in range(9)]
    spaces = Spaces(one=[*pages, [space("DOC", "Our Docs"), space("~ann", "Docs", "personal")]])
    first = await _list(spaces, query=" our  DOCS ")
    # Nothing found yet after some calls, but the list goes on.
    assert first.sources == [] and first.next_cursor == "acme.atlassian.net/8"
    second = await _list(spaces, query="docs", cursor=first.next_cursor)
    assert [s.provider_source_id.partition("/")[2] for s in second.sources] == ["DOC", "~ann"]


async def test_one_site_is_not_named_in_the_list() -> None:
    credential = {**CREDENTIAL, "accessible_resources": [resource(ONE, ACME.url)]}
    found = await _list(Spaces(one=[[space("DOC", "Docs")]]), credential)
    assert [s.name for s in found.sources] == ["Docs (DOC)"]


async def test_an_older_sign_in_cannot_list_spaces() -> None:
    with pytest.raises(ConnectorPermissionError, match="Connect Confluence again"):
        await _list(Spaces(), {**CREDENTIAL, "scopes": SCOPES})
