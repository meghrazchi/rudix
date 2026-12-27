"""Reads records, notes, files, and permissions for one adapter call.

The caches live as long as the call: one adapter object serves every organization.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.pipedrive.access import (
    Directory,
    all_may_read,
    item_access,
    read_directory,
)
from app.domains.connectors.providers.pipedrive.client import (
    MAX_FILE_BYTES,
    Params,
    PipedriveClient,
    PipedriveNotFoundError,
)
from app.domains.connectors.providers.pipedrive.config import PipedriveConfig
from app.domains.connectors.providers.pipedrive.normalizer import (
    file_item,
    file_mime,
    html_to_text,
    money,
    parse_time,
    record_id,
    record_item,
    title_of,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

NOTES_PER_PAGE = 100
MAX_NOTE_PAGES = 5
MAX_NAME_PAGES = 20
_PLURAL = {"deal": "deals", "organization": "organizations", "person": "persons", "lead": "leads"}
_NOTE_FILTER = {"deal": "deal_id", "organization": "org_id", "lead": "lead_id"}
# A note that also hangs on something else may be meant for fewer people than the organization.
_OTHER_LINKS = ("deal_id", "lead_id", "person_id", "project_id", "task_id")


def rows_of(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data")
    if data is None:
        return []
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ConnectorProviderUnavailableError("Pipedrive returned an invalid list")
    return data


async def page_v2(
    client: PipedriveClient, path: str, params: Params, at: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """One page of a cursor list and the cursor of the next one."""
    payload = await client.get(path, {**params, "cursor": at} if at else params)
    following = (payload.get("additional_data") or {}).get("next_cursor")
    if following is not None and (not isinstance(following, str) or following == at):
        raise ConnectorProviderUnavailableError("Pipedrive repeated a paging cursor")
    return rows_of(payload), following or None


async def page_v1(
    client: PipedriveClient, path: str, params: Params, start: int
) -> tuple[list[dict[str, Any]], int | None]:
    """One page of an offset list and the offset of the next one."""
    payload = await client.get(path, {**params, "start": start})
    rows = rows_of(payload)
    extra = payload.get("additional_data") or {}
    paging = extra.get("pagination") or extra
    if not paging.get("more_items_in_collection"):
        return rows, None
    following = paging.get("next_start", start + len(rows))
    if not isinstance(following, int) or following <= start:
        raise ConnectorProviderUnavailableError("Pipedrive list did not move on")
    return rows, following


class Reader:
    def __init__(
        self,
        client: PipedriveClient,
        config: PipedriveConfig,
        *,
        organization_id: str = "",
        connection_id: str = "",
        external_source_id: str | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self._ids = (organization_id, connection_id, external_source_id)
        self._directory: Directory | None = None
        self._permitted: dict[tuple[str, str], frozenset[int] | None] = {}
        self._names: dict[tuple[str, str], str | None] = {}
        self._there: dict[tuple[str, str], bool] = {}
        self._lists: dict[str, dict[int, str]] = {}

    # -- people and permissions -------------------------------------------------

    async def directory(self) -> Directory:
        if self._directory is None:
            users = rows_of(await self.client.get("/api/v1/users"))
            # The list marks the connected person; ask only when it does not clearly.
            marked = [row for row in users if row.get("is_you") is True]
            me = marked[0] if len(marked) == 1 else None
            if me is None:
                me = (await self.client.get("/api/v1/users/me")).get("data") or {}
            settings = f"{self.config.objects}{self.config.include_notes}"
            self._directory = read_directory(users, me, f"{settings}{self.config.include_files}")
        return self._directory

    async def permitted(self, kind: str, key: str) -> frozenset[int] | None:
        """The users Pipedrive permits to see a record; None when it does not tell."""
        if kind not in _PLURAL:
            return None
        if (kind, key) not in self._permitted:
            found: frozenset[int] | None = None
            try:
                payload = await self.client.get(f"/api/v1/{_PLURAL[kind]}/{key}/permittedUsers")
            except (ConnectorContentError, ConnectorPermissionError):
                payload = {}
            data = payload.get("data")
            if isinstance(data, list) and all(type(value) is int for value in data):
                found = frozenset(data)
            self._permitted[(kind, key)] = found
        return self._permitted[(kind, key)]

    async def access(self, links: list[tuple[str, str]]) -> ItemAccess:
        """Who may see every one of ``links``."""
        found = [await self.permitted(kind, key) for kind, key in links]
        known = [users for users in found if users is not None]
        if not known or len(known) != len(found):
            return ItemAccess.unknown()
        return item_access(frozenset.intersection(*known), await self.directory())

    # -- records ------------------------------------------------------------------

    async def record(self, kind: str, key: str) -> dict[str, Any] | None:
        """A record that exists now, else None."""
        params: Params = {} if kind == "lead" else {"include_fields": "notes_count,files_count"}
        version = "v1" if kind == "lead" else "v2"
        try:
            payload = await self.client.get(f"/api/{version}/{_PLURAL[kind]}/{key}", params)
        except PipedriveNotFoundError:
            return None
        row = payload.get("data")
        if not isinstance(row, dict) or record_id(kind, row.get("id")) != key:
            raise ConnectorProviderUnavailableError("Pipedrive returned another record")
        return None if is_gone(kind, row) else row

    async def _linked_name(self, kind: str, value: Any, access: ItemAccess) -> str | None:
        """The name of a linked person or organization, only when every reader may see it."""
        key = record_id(kind, value)
        if key is None:
            return None
        if not all_may_read(access, await self.permitted(kind, key), await self.directory()):
            return None
        if (kind, key) not in self._names:
            try:
                payload = await self.client.get(f"/api/v2/{_PLURAL[kind]}/{key}")
            except (ConnectorContentError, ConnectorPermissionError):
                payload = {}
            data = payload.get("data")
            name = data.get("name") if isinstance(data, dict) else None
            self._names[(kind, key)] = " ".join(str(name or "").split()) or None
        return self._names[(kind, key)]

    async def _named(self, what: str, value: Any) -> str | None:
        """The name of a pipeline or stage."""
        if not isinstance(value, int):
            return None
        if what not in self._lists:
            names: dict[int, str] = {}
            at: str | None = None
            for _ in range(MAX_NAME_PAGES):
                rows, at = await page_v2(self.client, f"/api/v2/{what}", {"limit": 500}, at)
                names.update({row.get("id", 0): str(row.get("name") or "") for row in rows})
                if at is None:
                    break
            self._lists[what] = names
        return self._lists[what].get(value) or None

    async def _notes(self, kind: str, row: Mapping[str, Any]) -> list[Entry]:
        if not self.config.include_notes or row.get("notes_count") == 0:
            return []
        directory = await self.directory()
        entries: list[Entry] = []
        start: int | None = 0
        for _ in range(MAX_NOTE_PAGES):
            params: Params = {
                _NOTE_FILTER[kind]: row["id"],
                "limit": NOTES_PER_PAGE,
                "sort": "add_time ASC",
            }
            notes, start = await page_v1(self.client, "/api/v1/notes", params, start or 0)
            for note in notes:
                if note.get("active_flag") is False or note_parent(note) != (kind, str(row["id"])):
                    continue
                entries.append(
                    Entry(
                        author=directory.name(note.get("user_id")) or "Note",
                        text=html_to_text(note.get("content")),
                        created_at=parse_time(note.get("add_time")),
                    )
                )
            if start is None:
                break
        return entries

    async def text(self, kind: str, row: Mapping[str, Any], access: ItemAccess) -> str:
        directory = await self.directory()
        org_id = row.get("organization_id" if kind == "lead" else "org_id")
        fields: dict[str, str | None] = {"Type": kind.capitalize()}
        if kind == "organization":
            address = row.get("address")
            fields["Address"] = address.get("value") if isinstance(address, dict) else None
            fields["Website"] = _plain(row.get("website"))
        else:
            worth = row.get("value")
            fields["Value"] = (
                money(worth.get("amount"), worth.get("currency"))
                if isinstance(worth, dict)
                else money(worth, row.get("currency"))
            )
            if kind == "deal":
                fields["Status"] = _plain(row.get("status"))
                fields["Pipeline"] = await self._named("pipelines", row.get("pipeline_id"))
                fields["Stage"] = await self._named("stages", row.get("stage_id"))
                fields["Lost reason"] = _plain(row.get("lost_reason"))
            fields["Expected close"] = _plain(row.get("expected_close_date"))
            fields["Organization"] = await self._linked_name("organization", org_id, access)
            fields["Contact"] = await self._linked_name("person", row.get("person_id"), access)
        if row.get("is_archived") is True:
            fields["Archived"] = "yes"
        fields["Owner"] = directory.name(row.get("owner_id"))
        return render_document(
            title_of(kind, row, str(row["id"])),
            fields=fields,
            entries=await self._notes(kind, row),
        )

    async def build_record(
        self, kind: str, row: Mapping[str, Any]
    ) -> tuple[NormalizedExternalItem, str]:
        key = record_id(kind, row.get("id"))
        if key is None:
            raise ConnectorProviderUnavailableError("Pipedrive returned a record without an id")
        access = await self.access([(kind, key)])
        text = await self.text(kind, row, access)
        return record_item(kind, row, text, access, **self._owner()), text

    # -- files ----------------------------------------------------------------------

    def file_links(self, row: Mapping[str, Any]) -> list[tuple[str, str]] | None:
        """The records a wanted file hangs on, its parent first; None for other files."""
        if not self.config.include_files or record_id("file", row.get("id")) is None:
            return None
        # Mail attachments, activity files, inline images, and Google Drive links stay out.
        if (
            row.get("active_flag") is False
            or row.get("inline_flag")
            or row.get("mail_message_id")
            or row.get("mail_template_id")
            or row.get("activity_id")
            or str(row.get("remote_location") or "").lower() in ("googledrive", "google_drive")
            or file_mime(row) is None
            or not isinstance(size := row.get("file_size"), int)
            or not 0 < size <= MAX_FILE_BYTES
        ):
            return None
        links = [
            (kind, key)
            for kind, name in (("deal", "deal_id"), ("lead", "lead_id"), ("organization", "org_id"))
            if (key := record_id(kind, row.get(name)))
        ]
        if not links or f"{links[0][0]}s" not in self.config.objects:
            return None
        # Who sees a product or a project is not known here, so such a file stays closed.
        for kind in ("person", "product", "project"):
            if key := record_id(kind, row.get(f"{kind}_id")):
                links.append((kind, key))
        return links

    async def live_links(self, row: Mapping[str, Any]) -> list[tuple[str, str]] | None:
        """``file_links``, but None when the record of the file is deleted or converted."""
        links = self.file_links(row)
        if links is None:
            return None
        parent = links[0]
        if parent not in self._there:
            try:
                self._there[parent] = await self.record(*parent) is not None
            except ConnectorPermissionError:
                self._there[parent] = True  # it exists; its readers decide
        return links if self._there[parent] else None

    async def build_file(self, row: Mapping[str, Any]) -> NormalizedExternalItem | None:
        links = await self.live_links(row)
        if links is None:
            return None
        return file_item(row, links[0], await self.access(links), **self._owner())

    async def file_row(self, key: str) -> dict[str, Any] | None:
        try:
            row = (await self.client.get(f"/api/v1/files/{key}")).get("data")
        except PipedriveNotFoundError:
            return None
        if not isinstance(row, dict) or record_id("file", row.get("id")) != key:
            raise ConnectorContentError("Pipedrive returned another file")
        return row

    def _owner(self) -> dict[str, Any]:
        organization_id, connection_id, source = self._ids
        return {
            "origin": self.config.origin,
            "organization_id": UUID(organization_id),
            "connection_id": UUID(connection_id),
            "external_source_id": UUID(source) if source else None,
        }


def is_gone(kind: str, row: Mapping[str, Any]) -> bool:
    """Deleted, or a lead that became a deal."""
    if row.get("is_deleted") is True or row.get("status") == "deleted":
        return True
    return kind == "lead" and row.get("deal_id") is not None


def note_parent(note: Mapping[str, Any]) -> tuple[str, str] | None:
    """The one record whose document holds this note."""
    if key := record_id("deal", note.get("deal_id")):
        return "deal", key
    if key := record_id("lead", note.get("lead_id")):
        return "lead", key
    if any(note.get(name) for name in _OTHER_LINKS):
        return None
    key = record_id("organization", note.get("org_id"))
    return ("organization", key) if key else None


def _plain(value: Any) -> str | None:
    return value if isinstance(value, str) else None
