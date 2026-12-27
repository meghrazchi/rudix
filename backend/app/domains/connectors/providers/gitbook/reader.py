"""What the adapter asks GitBook: the organization, its spaces, pages, and readers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.gitbook.access import (
    Members,
    active_members,
    is_public_site,
    open_spaces,
    space_readers,
    valid_id,
)
from app.domains.connectors.providers.gitbook.client import (
    GitBookClient,
    GitBookDeniedError,
    GitBookNotFoundError,
)
from app.domains.connectors.providers.gitbook.config import Settings
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# One record that cannot be read: refused, deleted, malformed, or too large.
UNREADABLE = (ConnectorContentError, ConnectorPermissionError)

# GitBook says this token may not have it (any more).
LOST = (GitBookNotFoundError, GitBookDeniedError)

Rows = list[dict[str, Any]]


@dataclass(frozen=True)
class Audience:
    """What decides the readers of every space; read once for a run."""

    members: Members
    public: frozenset[str]


@dataclass(frozen=True)
class SpaceAccess:
    pages: ItemAccess
    # For pages that only some visitors of a public site get to see.
    conditional: ItemAccess


@dataclass(frozen=True)
class Catalog:
    organization: str
    # The live spaces of the organization, by id.
    spaces: Mapping[str, dict[str, Any]]
    # The ids of the chosen ones.
    selected: frozenset[str]
    # Collection id to the id of the collection above it.
    parents: Mapping[str, str | None]


async def organization_id(client: GitBookClient, wanted: str) -> str:
    """One connection reads one organization."""
    found = [org for row in await client.rows("/orgs") if (org := valid_id(row.get("id")))]
    if wanted:
        if wanted in found:
            return wanted
        raise ConnectorPermissionError("The GitBook token does not reach this organization.")
    if len(found) == 1:
        return found[0]
    if not found:
        raise ConnectorPermissionError("The GitBook token reaches no organization.")
    raise ConnectorPermissionError(
        "The GitBook token reaches more than one organization. Enter the Organization ID."
    )


def _by_id(rows: Rows) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        row_id = valid_id(row.get("id"))
        if row_id is None:
            raise ConnectorProviderUnavailableError("A GitBook record has no usable id.")
        found[row_id] = row
    return found


async def list_spaces(client: GitBookClient, organization: str) -> dict[str, dict[str, Any]]:
    rows = _by_id(await client.rows(f"/orgs/{organization}/spaces"))
    return {key: row for key, row in rows.items() if not row.get("deletedAt")}


async def list_collections(client: GitBookClient, organization: str) -> dict[str, dict[str, Any]]:
    return _by_id(await client.rows(f"/orgs/{organization}/collections"))


def is_chosen(
    space_id: str,
    space: Mapping[str, Any],
    settings: Settings,
    parents: Mapping[str, str | None],
) -> bool:
    if space_id in settings.spaces:
        return True
    above = valid_id(space.get("parent"))
    seen: set[str] = set()
    while above is not None and above not in seen:
        if above in settings.collections:
            return True
        seen.add(above)
        above = parents.get(above)
    return False


async def catalog(client: GitBookClient, settings: Settings) -> Catalog:
    organization = await organization_id(client, settings.organization_id)
    spaces = await list_spaces(client, organization)
    parents: dict[str, str | None] = {}
    if settings.collections:
        rows = await list_collections(client, organization)
        parents = {key: valid_id(row.get("parent")) for key, row in rows.items()}
    # A list without any space tells nothing: nothing may be removed because of it. When other
    # spaces are listed, a chosen one that is missing is asked for by id.
    if not spaces and not settings.collections & parents.keys():
        raise ConnectorPermissionError(
            "None of the chosen GitBook spaces or collections can be read. Nothing was removed."
        )
    selected = frozenset(
        key for key, row in spaces.items() if is_chosen(key, row, settings, parents)
    )
    return Catalog(organization, spaces, selected, parents)


async def _public_spaces(client: GitBookClient, organization: str) -> frozenset[str]:
    """Spaces on the open web. What cannot be read is not counted as public."""
    path = f"/orgs/{organization}/sites"
    try:
        sites = await client.rows(path)
    except UNREADABLE:
        return frozenset()
    found: set[str] = set()
    for site in sites:
        site_id = valid_id(site.get("id"))
        if site_id is None or not is_public_site(site):
            continue
        try:
            # One answer with the sections and their conditions.
            structure = await client.record(f"{path}/{site_id}/structure")
        except UNREADABLE:
            continue
        found |= open_spaces(structure)
    return frozenset(found)


async def audience(client: GitBookClient, organization: str) -> Audience:
    members = active_members(await client.rows(f"/orgs/{organization}/members"))
    return Audience(members, await _public_spaces(client, organization))


async def space_access(client: GitBookClient, space_id: str, who: Audience) -> SpaceAccess:
    try:
        rows = await client.rows(f"/spaces/{space_id}/permissions/aggregate")
        readers = space_readers(rows, who.members)
    except UNREADABLE:
        readers = ItemAccess.unknown()
    pages = ItemAccess.public() if space_id in who.public else readers
    return SpaceAccess(pages=pages, conditional=readers)


async def page_tree(client: GitBookClient, space_id: str) -> list[Any]:
    data = await client.record(f"/spaces/{space_id}/content/pages")
    pages = data.get("pages")
    if not isinstance(pages, list):
        raise ConnectorContentError("The GitBook page list is not a list.")
    return pages


async def probe_space(
    client: GitBookClient, settings: Settings, known: Catalog, space_id: str
) -> tuple[str, dict[str, Any] | None]:
    """For a space that is not among the chosen ones of the list: ``unchosen``, ``lost``
    (GitBook says it is gone or closed to this token), ``live`` (chosen and readable after all),
    or ``unclear``. A temporary error is raised.
    """
    if space_id in known.spaces:
        return "unchosen", None
    try:
        space = await client.record(f"/spaces/{space_id}")
    except LOST:
        return "lost", None
    except UNREADABLE:
        return "unclear", None
    if space.get("deletedAt") or space.get("organization") != known.organization:
        return "lost", None
    if not is_chosen(space_id, space, settings, known.parents):
        return "unchosen", None
    return "live", space
