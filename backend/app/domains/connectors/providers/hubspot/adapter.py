"""HubSpot adapter.

Search is used only to find record ids, as a key window: sorted by ``hs_object_id`` and
filtered to ids above the last one, plus the last-modified bound. No request ever pages by
offset, so the 10,000 result cap of search is never reached, records that change during a
run cannot shift others out of a page, and equal timestamps cannot stall it.

Full-pass cursor: {phase: "full", object, after_id, started, floor}
Delta cursor:     {phase: "delta", since} between runs; during a run also
                  {started, stage, object, after_id | after}
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.hubspot.access import SUPER_ADMINS, active_super_admins
from app.domains.connectors.providers.hubspot.client import VERSION, HubSpotClient
from app.domains.connectors.providers.hubspot.config import SyncConfig, read_config
from app.domains.connectors.providers.hubspot.normalizer import SPECS, normalize_record, parse_time
from app.domains.connectors.providers.hubspot.records import (
    BATCH_SIZE,
    associated_ids,
    list_all,
    next_after,
    read_records,
    results_of,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

OVERLAP_MS = 10 * 60 * 1000
_MONTH_MS = 30 * 24 * 60 * 60 * 1000
# One page can need more calls than a 10 second window allows, so short limits are waited out
# inside the call; otherwise the engine would retry the same page and hit the limit again.
_RATE_RETRIES = 3
# Paging tokens could cycle; no real run needs this many pages.
MAX_DELTA_PAGES = 100_000
_STAGES = ("records", "archived", "notes", "archived_notes")


class HubSpotConnectorAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._sleep = sleep

    def _client(self, credential: dict[str, Any]) -> HubSpotClient:
        token = str(credential.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("HubSpot credential has no access token")
        options: dict[str, Any] = {
            "transport": self._transport,
            "rate_limit_retries": _RATE_RETRIES,
        }
        if self._sleep is not None:
            options["sleep"] = self._sleep
        return HubSpotClient(token, **options)

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        client = self._client(decrypted_credential)
        config = read_config(decrypted_credential)
        if cursor.get("phase") != "full":
            # An empty first page: the stored cursor after a full pass is never empty.
            started = self._now_ms()
            floor = started - config.history_months * _MONTH_MS if config.history_months else 0
            first = {"phase": "full", "object": 0, "after_id": "0"}
            return ItemPage(
                items=[], next_cursor={**first, "started": started, "floor": floor}, has_more=True
            )
        index = int(cursor["object"])
        if index >= len(config.objects):
            return ItemPage(items=[])
        object_type = config.objects[index]
        ids, more = await self._search(
            client, object_type, str(cursor["after_id"]), int(cursor["floor"]), page_size
        )
        items = await self._items(
            client,
            config,
            object_type,
            ids,
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        following = _advance(cursor, index, len(config.objects), ids[-1] if more else None)
        return ItemPage(
            items=[item for item, _ in items],
            next_cursor=following,
            has_more=following is not None,
        )

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        client = self._client(decrypted_credential)
        config = read_config(decrypted_credential)
        state = dict(cursor)
        if not {"stage", "since", "started"} & state.keys():
            # Without a starting point the changes since the last run cannot be named.
            return DeltaPage(full_pass_needed=True)
        if "stage" not in state:
            # The cursor of a full pass starts from when that pass started.
            since = state.get("started") if state.get("phase") == "full" else state.get("since")
            state = {
                "phase": "delta",
                "since": int(since or 0),
                "pages": 0,
                "started": self._now_ms(),
                "stage": "records",
                "object": 0,
                "after_id": "0",
            }
        after_time = max(0, int(state["since"]) - OVERLAP_MS)
        stage = str(state["stage"])
        index = int(state["object"])
        ids_of: dict[str, Any] = {
            "organization_id": organization_id,
            "connection_id": connection_id,
            "external_source_id": external_source_id,
        }
        changes: list[DeltaItem] = []
        position: tuple[str, str] | None = None

        if stage in ("records", "archived") and index >= len(config.objects):
            pass  # The object list was shortened while the run was interrupted.
        elif stage == "records":
            object_type = config.objects[index]
            ids, more = await self._search(
                client, object_type, str(state["after_id"]), after_time, page_size
            )
            for item, record in await self._items(client, config, object_type, ids, **ids_of):
                changes += _merged_away(object_type, record)
                changes.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
            position = ("after_id", ids[-1]) if more else None
        elif stage == "archived":
            object_type = config.objects[index]
            payload = await self._archived(client, object_type, state.get("after"))
            for row in results_of(payload):
                stamp = row.get("archivedAt")
                if stamp is None or parse_time(stamp).timestamp() * 1000 >= after_time:
                    changes.append(
                        DeltaItem(provider_item_id=f"{object_type}:{row['id']}", is_deleted=True)
                    )
            position = _list_position(payload, state.get("after"))
        elif stage == "notes":
            ids, more = await self._search(
                client, "notes", str(state["after_id"]), after_time, page_size
            )
            for object_type in config.objects:
                linked = await associated_ids(client, "notes", object_type, ids)
                changes += await self._refresh(client, config, object_type, linked, **ids_of)
            position = ("after_id", ids[-1]) if more else None
        else:
            payload = await self._archived(
                client, "notes", state.get("after"), associations=",".join(config.objects)
            )
            rows = [
                row
                for row in results_of(payload)
                if parse_time(row.get("archivedAt")).timestamp() * 1000 >= after_time
            ]
            for object_type in config.objects:
                linked = {str(row["id"]): _embedded(row, object_type) for row in rows}
                changes += await self._refresh(client, config, object_type, linked, **ids_of)
            position = _list_position(payload, state.get("after"))

        following = _next_stage(state, position, config)
        if following is None:
            return DeltaPage(
                items=changes, next_cursor={"phase": "delta", "since": state["started"]}
            )
        return DeltaPage(items=changes, next_cursor=following, has_more=True)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        object_type, _, record_id = provider_item_id.partition(":")
        if object_type not in SPECS or not (record_id.isascii() and record_id.isdigit()):
            return None
        client = self._client(decrypted_credential)
        config = read_config(decrypted_credential)
        records = await read_records(
            client,
            object_type,
            [record_id],
            extras=config.extras[object_type],
            include_notes=config.include_notes,
        )
        if not records:
            return None
        return records[0][1].encode("utf-8"), f"{object_type}-{record_id}.txt", "text/plain"

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if SUPER_ADMINS not in group_ids:
            return []
        client = self._client(decrypted_credential)
        try:
            settings_users = await list_all(client, f"/settings/users/{VERSION}", {"limit": "100"})
            crm_users = await list_all(
                client,
                f"/crm/objects/{VERSION}/users",
                {"limit": "100", "properties": "hs_internal_user_id,hs_deactivated"},
            )
        except ConnectorPermissionError:
            # The right to check is gone: nobody keeps access through an unchecked list.
            return [GroupMembers(group_id=SUPER_ADMINS)]
        members = active_super_admins(settings_users, crm_users)
        return [GroupMembers(group_id=SUPER_ADMINS, members=tuple(members))]

    # -- helpers -----------------------------------------------------------------

    async def _search(
        self,
        client: HubSpotClient,
        object_type: str,
        after_id: str,
        modified_from: int,
        page_size: int,
    ) -> tuple[list[str], bool]:
        """The next ids above ``after_id`` and whether there are more."""
        filters = [{"propertyName": "hs_object_id", "operator": "GT", "value": after_id}]
        if modified_from:
            filters.append(
                {
                    "propertyName": "hs_lastmodifieddate",
                    "operator": "GTE",
                    "value": str(modified_from),
                }
            )
        payload = await client.post(
            f"/crm/objects/{VERSION}/{object_type}/search",
            {
                "filterGroups": [{"filters": filters}],
                "sorts": ["hs_object_id"],
                "properties": ["hs_object_id"],
                "limit": max(1, min(page_size, BATCH_SIZE)),
            },
        )
        ids = [str(row.get("id") or "") for row in results_of(payload)]
        total = payload.get("total")
        if not isinstance(total, int):
            raise ConnectorProviderUnavailableError("HubSpot search has no total")
        previous = int(after_id)
        for value in ids:
            if not value.isdigit() or int(value) <= previous:
                raise ConnectorProviderUnavailableError("HubSpot search is not in id order")
            previous = int(value)
        if not ids and total > 0:
            raise ConnectorProviderUnavailableError("HubSpot search returned an empty page")
        return ids, bool(ids) and (next_after(payload) is not None or total > len(ids))

    async def _archived(
        self,
        client: HubSpotClient,
        object_type: str,
        after: str | None,
        *,
        associations: str | None = None,
    ) -> dict[str, Any]:
        params = {"archived": "true", "limit": str(BATCH_SIZE)}
        if associations:
            params["associations"] = associations
        if after:
            params["after"] = after
        return await client.get(f"/crm/objects/{VERSION}/{object_type}", params)

    async def _items(
        self,
        client: HubSpotClient,
        config: SyncConfig,
        object_type: str,
        ids: list[str],
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
    ) -> list[tuple[NormalizedExternalItem, dict[str, Any]]]:
        records = await read_records(
            client,
            object_type,
            ids,
            extras=config.extras[object_type],
            include_notes=config.include_notes,
        )
        return [
            (
                normalize_record(
                    object_type,
                    record,
                    text,
                    hub_id=config.hub_id,
                    organization_id=UUID(organization_id),
                    connection_id=UUID(connection_id),
                    external_source_id=UUID(external_source_id) if external_source_id else None,
                ),
                record,
            )
            for record, text in records
        ]

    async def _refresh(
        self,
        client: HubSpotClient,
        config: SyncConfig,
        object_type: str,
        linked: dict[str, list[str]],
        **ids_of: Any,
    ) -> list[DeltaItem]:
        """Records whose notes changed, read again."""
        parents = sorted({value for values in linked.values() for value in values}, key=int)
        return [
            DeltaItem(provider_item_id=item.provider_item_id, item=item)
            for item, _ in await self._items(client, config, object_type, parents, **ids_of)
        ]


def _advance(cursor: dict, index: int, count: int, after_id: str | None) -> dict | None:
    if after_id is not None:
        return {**cursor, "after_id": after_id}
    if index + 1 < count:
        return {**cursor, "object": index + 1, "after_id": "0"}
    return None


def _list_position(payload: dict[str, Any], current: str | None) -> tuple[str, str] | None:
    after = next_after(payload)
    if after is None:
        return None
    if after == current:
        raise ConnectorProviderUnavailableError("HubSpot repeated a paging token")
    return "after", after


def _next_stage(state: dict, position: tuple[str, str] | None, config: SyncConfig) -> dict | None:
    base = {key: state[key] for key in ("phase", "since", "started", "stage", "object")}
    base["pages"] = int(state.get("pages", 0)) + 1
    if base["pages"] > MAX_DELTA_PAGES:
        raise ConnectorProviderUnavailableError("HubSpot changes did not end")
    if position is not None:
        key, value = position
        return {**base, "after_id": "0", key: value}
    stage = str(state["stage"])
    if stage in ("records", "archived") and int(state["object"]) + 1 < len(config.objects):
        return {**base, "object": int(state["object"]) + 1, "after_id": "0"}
    following = _STAGES.index(stage) + 1
    if following >= len(_STAGES) or (_STAGES[following] == "notes" and not config.include_notes):
        return None
    return {**base, "stage": _STAGES[following], "object": 0, "after_id": "0"}


def _merged_away(object_type: str, record: dict[str, Any]) -> list[DeltaItem]:
    """Records merged into this one no longer exist on their own."""
    merged = str((record.get("properties") or {}).get("hs_merged_object_ids") or "")
    return [
        DeltaItem(provider_item_id=f"{object_type}:{value}", is_deleted=True)
        for part in merged.split(";")
        if (value := part.strip()).isdigit() and value != str(record["id"])
    ]


def _embedded(row: dict[str, Any], object_type: str) -> list[str]:
    results = ((row.get("associations") or {}).get(object_type) or {}).get("results") or []
    return [str(entry["id"]) for entry in results if str(entry.get("id") or "").isdigit()]
