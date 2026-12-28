"""One record read by id, with its comments and requirements."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.aha.access import as_id, record_access
from app.domains.connectors.providers.aha.client import (
    REFUSED,
    AhaClient,
    AhaNotFoundError,
    AhaTooLargeError,
)
from app.domains.connectors.providers.aha.normalizer import Requirement, record_text
from app.domains.connectors.schemas.access import ItemAccess

COMMENTS_PER_PAGE = 50
SMALL_COMMENTS_PER_PAGE = 10
MAX_COMMENT_PAGES = 3
# Requirements of one feature whose comments are read.
MAX_COMMENTED_REQUIREMENTS = 10
UNREAD_NOTE = "\n[Some comments could not be read.]\n"


@dataclass(frozen=True)
class Read:
    record: Mapping[str, Any]
    # The workspace the record says it belongs to; None when it does not say.
    workspace: str | None
    text: str
    access: ItemAccess


async def fetch(client: AhaClient, kind: str, record_id: str) -> Mapping[str, Any]:
    record = await client.record(f"/{kind}s/{record_id}", kind)
    if as_id(record.get("id")) != record_id:
        raise AhaNotFoundError("Aha! answered with another record.")
    return record


async def _comments(
    client: AhaClient, path: str, record: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], str]:
    """The comments, and a note when some are missing."""
    if record.get("comments_count") == 0:
        return [], ""
    for per_page in (COMMENTS_PER_PAGE, SMALL_COMMENTS_PER_PAGE):
        found: list[dict[str, Any]] = []
        try:
            for number in range(1, MAX_COMMENT_PAGES + 1):
                rows, more = await client.page(path, "comments", number, per_page)
                found += rows
                if not more:
                    return found, ""
            return found, UNREAD_NOTE
        except AhaTooLargeError:
            continue
        except REFUSED:
            break
    return [], UNREAD_NOTE


async def _requirements(client: AhaClient, record: Mapping[str, Any]) -> list[Requirement]:
    rows = record.get("requirements")
    ordered = sorted(
        (row for row in rows if isinstance(row, Mapping)) if isinstance(rows, list) else [],
        key=lambda row: (str(row.get("reference_num") or ""), str(row.get("id") or "")),
    )
    found: list[Requirement] = []
    asked = 0
    for row in ordered:
        requirement_id = as_id(row.get("id"))
        comments: list[dict[str, Any]] = []
        note = ""
        if requirement_id and row.get("comments_count") != 0:
            if asked < MAX_COMMENTED_REQUIREMENTS:
                asked += 1
                path = f"/requirements/{requirement_id}/comments"
                comments, note = await _comments(client, path, row)
            else:
                note = UNREAD_NOTE
        found.append(Requirement(row, comments, note))
    return found


async def complete(client: AhaClient, kind: str, record: Mapping[str, Any]) -> Read:
    record_id = as_id(record.get("id"))
    comments, note = await _comments(client, f"/{kind}s/{record_id}/comments", record)
    requirements = await _requirements(client, record) if kind == "feature" else []
    workspace = as_id(record.get("product_id"))
    text = record_text(kind, record, comments, requirements, note)
    return Read(record, workspace, text, record_access(kind, workspace))
