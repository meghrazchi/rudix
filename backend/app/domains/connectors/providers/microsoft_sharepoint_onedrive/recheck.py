"""Permissions of stored files, read again in batches without listing the libraries."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.access import item_access
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.drives import GraphDrives
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import (
    permission_import_behavior,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import GRAPH_BASE
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import split_composite_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderUnavailableError,
)

# The most requests that one JSON batch takes.
BATCH = 20


class GraphRecheck(GraphDrives):
    async def _access_of(
        self, provider_item_ids: Sequence[str], *, access_token: str, credential: dict[str, Any]
    ) -> dict[str, ItemAccess]:
        """Who can open each file now. Hidden, deleted, or unclear: unknown, which is closed.
        A file Microsoft had no answer for is left out."""
        if permission_import_behavior(credential) == "none":
            return {}
        places = []
        for provider_item_id in provider_item_ids:
            kind, parts = split_composite_id(provider_item_id)
            if kind == "item" and len(parts) == 2:
                places.append((provider_item_id, parts[0], parts[1]))
        found: dict[str, ItemAccess] = {}
        for start in range(0, len(places), BATCH):
            part = places[start : start + BATCH]
            answers = await self._batch(
                access_token,
                [
                    f"/drives/{quote(d, safe='!')}/items/{quote(i, safe='!')}/permissions"
                    for _, d, i in part
                ],
            )
            for (provider_item_id, drive_id, item_id), answer in zip(part, answers, strict=True):
                status, body = answer
                if status is None or status >= 500:
                    continue
                entries = body.get("value")
                if body.get("@odata.nextLink"):
                    _, access = await self._read_permissions(
                        access_token, credential, drive_id, item_id
                    )
                elif status == 200 and isinstance(entries, list):
                    access = item_access(entries, drive_id=drive_id)
                else:
                    access = ItemAccess.unknown()
                found[provider_item_id] = access
        accesses = await self._with_addresses(list(found.values()), access_token=access_token)
        return dict(zip(found, accesses, strict=True))

    async def _batch(
        self, access_token: str, paths: Sequence[str]
    ) -> list[tuple[int | None, dict[str, Any]]]:
        """Status and body of each path, in the order of ``paths``."""
        data = await self._request_json(
            access_token=access_token,
            url=f"{GRAPH_BASE}/$batch",
            body={
                "requests": [
                    {"id": str(number), "method": "GET", "url": path}
                    for number, path in enumerate(paths)
                ]
            },
        )
        responses = data.get("responses")
        if not isinstance(responses, list):
            raise ConnectorProviderUnavailableError("Microsoft Graph returned an invalid batch")
        answers: dict[str, tuple[int | None, dict[str, Any]]] = {}
        for response in responses:
            if not isinstance(response, dict) or not isinstance(response.get("status"), int):
                continue
            status, body = response["status"], response.get("body")
            headers = response.get("headers")
            raise_for_rate_limit(status, headers if isinstance(headers, dict) else {})
            if status == 401:
                raise ConnectorAuthError("Microsoft Graph returned 401 inside a batch")
            answers[str(response.get("id"))] = status, body if isinstance(body, dict) else {}
        return [answers.get(str(number), (None, {})) for number in range(len(paths))]
