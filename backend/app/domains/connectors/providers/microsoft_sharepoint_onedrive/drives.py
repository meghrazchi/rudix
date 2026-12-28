"""One page of a library or folder, for a full pass or a delta."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.access import (
    digest,
    item_access,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import (
    is_deleted,
    is_folder,
    permission_import_behavior,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import GRAPH_BASE
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.normalizer import (
    normalize_drive_item,
    parse_datetime,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.people import GraphPeople
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.watch import AccessWatch
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    DeltaItem,
)

# Room for a clock that is not exact. A folder made in this time counts as an old one, which
# can only lead to one more full pass.
_CLOCK_MARGIN = timedelta(minutes=5)
_ITEM_FIELDS = (
    "id,name,size,webUrl,createdDateTime,lastModifiedDateTime,parentReference,file,folder,"
    "deleted,eTag,cTag,createdBy,lastModifiedBy,sharepointIds"
)
_SNAPSHOT_FIELDS = ("grantedToV2", "grantedToIdentitiesV2", "inheritedFrom", "link")


@dataclass(frozen=True)
class Reading:
    """What every call of one sync page needs."""

    access_token: str
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None
    credential: dict[str, Any]

    @property
    def reads_permissions(self) -> bool:
        return permission_import_behavior(self.credential) != "none"


@dataclass
class SourcePart:
    """One page of a library or folder."""

    items: list[DeltaItem] = field(default_factory=list)
    next_url: str = ""
    # At the end: where the next delta starts.
    delta_url: str = ""
    # A folder that was there before has other readers now.
    readers_changed: bool = False


class GraphDrives(GraphPeople):
    async def _read_part(
        self,
        reading: Reading,
        *,
        drive_id: str,
        folder_id: str | None,
        site_id: str | None,
        url: str,
        page_size: int,
        watch: AccessWatch,
        since: datetime | None,
    ) -> SourcePart:
        """``since`` is the time of the last sync; without it, all items are read anew."""
        place = f"items/{folder_id}" if folder_id else "root"
        data = await self._request_json(
            access_token=reading.access_token,
            url=url or f"{GRAPH_BASE}/drives/{drive_id}/{place}/delta",
            params=None if url else {"$top": page_size},
        )
        part = SourcePart(
            next_url=str(data.get("@odata.nextLink") or ""),
            delta_url=str(data.get("@odata.deltaLink") or ""),
        )
        # In the order of the answer: when an item comes twice, the last one counts.
        rows: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        accesses: list[ItemAccess] = []
        for raw in data.get("value") or []:
            item_id = str(raw.get("id") or "").strip() if isinstance(raw, dict) else ""
            if not item_id:
                continue
            if is_deleted(raw):
                watch.forget(item_id)
                rows.append((raw, []))
                accesses.append(ItemAccess.unknown())
                continue
            permissions, access = await self._read_permissions(
                reading.access_token, reading.credential, drive_id, item_id
            )
            if reading.reads_permissions and is_folder(raw):
                mark = digest(access) or ""
                is_new = since is not None and _made_after(raw, since)
                if since is not None and watch.differs(item_id, mark, is_new=is_new):
                    part.readers_changed = True
                watch.learn(item_id, mark, is_root="root" in raw or item_id == folder_id)
            rows.append((raw, permissions))
            accesses.append(access)
        addressed = await self._with_addresses(accesses, access_token=reading.access_token)
        for (raw, permissions), access in zip(rows, addressed, strict=True):
            if is_deleted(raw):
                provider_item_id = f"item:{drive_id}:{str(raw['id']).strip()}"
                part.items.append(DeltaItem(provider_item_id=provider_item_id, is_deleted=True))
                continue
            item = normalize_drive_item(
                raw,
                organization_id=reading.organization_id,
                connection_id=reading.connection_id,
                external_source_id=reading.external_source_id,
                sync_version=1,
                site_id=site_id,
                drive_id=drive_id,
                permissions=permissions,
                access=access,
            )
            part.items.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
        return part

    async def _readers_changed(self, reading: Reading, drive_id: str, watch: AccessWatch) -> bool:
        """Whether the library, or one of the next few folders, has other readers now."""
        for folder_id in watch.due():
            _, access = await self._read_permissions(
                reading.access_token, reading.credential, drive_id, folder_id
            )
            if watch.differs(folder_id, digest(access) or "", is_new=False):
                return True
        return False

    async def _get_item(self, *, access_token: str, drive_id: str, item_id: str) -> dict[str, Any]:
        return await self._request_json(
            access_token=access_token,
            url=f"{GRAPH_BASE}/drives/{drive_id}/items/{item_id}",
            params={"$select": _ITEM_FIELDS},
        )

    async def _read_permissions(
        self, access_token: str, credential: dict[str, Any], drive_id: str, item_id: str
    ) -> tuple[list[dict[str, Any]], ItemAccess]:
        """A snapshot for display, and the readers."""
        if permission_import_behavior(credential) == "none":
            return [], ItemAccess.unknown()
        try:
            entries = await self._all_rows(
                access_token=access_token,
                url=f"{GRAPH_BASE}/drives/{drive_id}/items/{item_id}/permissions",
            )
        except (ConnectorPermissionError, ConnectorContentError):
            # Hidden, or deleted a moment ago. One such file must not stop the others, and an
            # entry keeps it from looking like a file without restrictions.
            return [{"id": None, "roles": [], "unreadable": True}], ItemAccess.unknown()
        snapshot = [
            {
                "id": entry.get("id"),
                "roles": entry.get("roles") or [],
                **{name: entry.get(name) for name in _SNAPSHOT_FIELDS},
            }
            for entry in entries
        ]
        return snapshot, item_access(entries, drive_id=drive_id)


def _made_after(item: dict[str, Any], since: datetime) -> bool:
    created = item.get("createdDateTime")
    return bool(created) and parse_datetime(str(created)) > since + _CLOCK_MARGIN
