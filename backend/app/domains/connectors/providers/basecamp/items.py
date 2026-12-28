"""Work on single items by their id: the content to ingest, and whether an item is gone."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domains.connectors.providers.basecamp.access import item_access
from app.domains.connectors.providers.basecamp.client import (
    BasecampClient,
    BasecampClosedError,
    BasecampNotFoundError,
)
from app.domains.connectors.providers.basecamp.config import Settings
from app.domains.connectors.providers.basecamp.normalizer import (
    BY_PREFIX,
    UPLOAD,
    Kind,
    Project,
    document_text,
    is_live,
    text_of,
    title_of,
    wanted_file,
    wanted_kinds,
)
from app.domains.connectors.providers.basecamp.reader import (
    read_comments,
    read_item,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    Download,
)

_ITEM = re.compile(r"([a-z]+):([0-9]{1,15}):([0-9]{1,15}):([0-9]{1,15})")


@dataclass(frozen=True)
class Ref:
    kind: Kind
    account: str
    project: str
    recording: str


def parse_item_id(value: str) -> Ref | None:
    found = _ITEM.fullmatch(value)
    if found is None or found[1] not in BY_PREFIX:
        return None
    return Ref(BY_PREFIX[found[1]], found[2], found[3], found[4])


def is_chosen(ref: Ref, settings: Settings) -> bool:
    return (
        ref.account == settings.account
        and ref.project in settings.projects
        and ref.kind in wanted_kinds(settings)
    )


async def read_content(
    client: BasecampClient, settings: Settings, ref: Ref, project: Project
) -> Download | None:
    """The text or bytes of an item with its readers at this moment."""
    row = await read_item(client, ref.account, project.id, ref.kind, ref.recording)
    if ref.kind.tool not in (project.tools or ()) or not is_live(row, ref.kind, project.id):
        raise ConnectorContentError("The Basecamp item is not available any more.")
    if ref.kind is UPLOAD:
        wanted = wanted_file(settings, row)
        if wanted is None:
            return None
        content = await client.download(
            ref.account, text_of(row.get("download_url")), settings.max_bytes
        )
        if content is None:
            return None
        access = item_access(ref.account, project.id, row, ())
        return Download(content, wanted[0], wanted[1], access)
    comments = await read_comments(client, settings, project.id, row)
    text = document_text(row, ref.kind, project.name, comments)
    access = item_access(ref.account, project.id, row, comments)
    return Download(text.encode("utf-8"), file_name(title_of(row)), "text/plain", access)


def file_name(title: str) -> str:
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in title[:100]) + ".txt"


async def is_gone(client: BasecampClient, settings: Settings, ref: Ref, project: Project) -> bool:
    """Read by id: deleted, trashed, archived, moved, closed to the signed-in account, or left
    out now. Unclear keeps it."""
    if ref.kind.tool not in (project.tools or ()):
        return True
    try:
        row = await read_item(client, ref.account, project.id, ref.kind, ref.recording)
    except (BasecampNotFoundError, BasecampClosedError):
        return True
    except ConnectorContentError:
        return False
    if not isinstance(row.get("status"), str):
        return False
    if not is_live(row, ref.kind, project.id):
        return True
    return ref.kind is UPLOAD and wanted_file(settings, row) is None
