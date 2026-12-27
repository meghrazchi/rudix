"""Reads records with their property labels, owner names, and notes, and renders them.

The full pass, the delta, and the download all use this, so the same record gives the same
text, and therefore the same hash, everywhere.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.domains.connectors.providers.hubspot.client import VERSION, HubSpotClient
from app.domains.connectors.providers.hubspot.normalizer import (
    MAX_NOTES,
    SPECS,
    PropertyDefinition,
    render_record,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

BATCH_SIZE = 100
MAX_ROUNDS = 100
_FEW_OWNERS = 5
_NOTE_PROPERTIES = ["hs_note_body", "hs_timestamp", "hubspot_owner_id"]
_ALWAYS = ("hubspot_owner_id", "hs_lastmodifieddate", "hs_merged_object_ids")


def chunks(values: list[str]) -> Iterable[list[str]]:
    for start in range(0, len(values), BATCH_SIZE):
        yield values[start : start + BATCH_SIZE]


def results_of(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The ``results`` list; an answer without one is an error, never an empty page."""
    results = payload.get("results")
    if not isinstance(results, list) or not all(isinstance(row, dict) for row in results):
        raise ConnectorProviderUnavailableError("HubSpot answer has no result list")
    return results


def next_after(payload: dict[str, Any]) -> str | None:
    after = ((payload.get("paging") or {}).get("next") or {}).get("after")
    return str(after) if after not in (None, "") else None


def _only_missing(payload: dict[str, Any]) -> None:
    """A partial answer may only lack things that do not exist."""
    for error in payload.get("errors") or []:
        if str(error.get("category")) != "OBJECT_NOT_FOUND" and "NO_ASSOCIATIONS" not in str(
            error.get("subCategory")
        ):
            raise ConnectorProviderUnavailableError("HubSpot answered only in part")


async def list_all(
    client: HubSpotClient, path: str, params: dict[str, str]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    query = dict(params)
    seen: set[str] = set()
    for _ in range(MAX_ROUNDS * 5):
        payload = await client.get(path, query)
        rows.extend(results_of(payload))
        after = next_after(payload)
        if after is None:
            return rows
        if after in seen:
            raise ConnectorProviderUnavailableError("HubSpot repeated a paging token")
        seen.add(after)
        query["after"] = after
    raise ConnectorProviderUnavailableError("HubSpot list did not end")


async def batch_read(
    client: HubSpotClient, object_type: str, ids: list[str], properties: list[str]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for chunk in chunks(ids):
        payload = await client.post(
            f"/crm/objects/{VERSION}/{object_type}/batch/read",
            {"properties": properties, "inputs": [{"id": value} for value in chunk]},
        )
        _only_missing(payload)
        rows.extend(results_of(payload))
    if any(not str(row.get("id") or "").isdigit() for row in rows):
        raise ConnectorProviderUnavailableError("HubSpot record has no id")
    return sorted(rows, key=lambda row: int(row["id"]))


async def associated_ids(
    client: HubSpotClient, from_type: str, to_type: str, ids: list[str]
) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {value: set() for value in ids}
    for chunk in chunks(ids):
        inputs: list[dict[str, str]] = [{"id": value} for value in chunk]
        for _ in range(MAX_ROUNDS):
            payload = await client.post(
                f"/crm/associations/{VERSION}/{from_type}/{to_type}/batch/read",
                {"inputs": inputs},
            )
            _only_missing(payload)
            inputs = []
            for row in results_of(payload):
                source = str((row.get("from") or {}).get("id") or "")
                found.setdefault(source, set()).update(
                    str(target["toObjectId"]) for target in row.get("to") or []
                )
                if after := next_after(row):
                    inputs.append({"id": source, "after": after})
            if not inputs:
                break
        else:
            raise ConnectorProviderUnavailableError("HubSpot associations did not end")
    return {key: sorted(value, key=int) for key, value in found.items()}


async def property_definitions(
    client: HubSpotClient, object_type: str, extras: tuple[str, ...]
) -> dict[str, PropertyDefinition]:
    """Non-sensitive properties (the API default). Unknown extra names are refused."""
    payload = await client.get(f"/crm/properties/{VERSION}/{object_type}")
    definitions = {
        str(row["name"]): PropertyDefinition(
            label=str(row.get("label") or row["name"]),
            options={
                str(option.get("value")): str(option.get("label") or option.get("value"))
                for option in row.get("options") or []
            },
        )
        for row in results_of(payload)
        if row.get("name") and row.get("dataSensitivity", "non_sensitive") == "non_sensitive"
    }
    unknown = sorted(set(extras) - set(definitions))
    if unknown:
        raise ConnectorContentError(
            f"Unknown or sensitive HubSpot {object_type} properties: {', '.join(unknown)[:200]}"
        )
    return definitions


async def owner_names(client: HubSpotClient, owner_ids: set[str]) -> dict[str, str]:
    """Display names of owners. Without the owners scope records carry no names."""
    wanted = {value for value in owner_ids if value.isdigit()}
    path = f"/crm/owners/{VERSION}"
    rows: list[dict[str, Any]] = []
    try:
        for archived in ("false", "true"):
            missing = wanted - {str(row.get("id")) for row in rows}
            if not missing:
                break
            if len(wanted) > _FEW_OWNERS:
                rows += await list_all(client, path, {"limit": "100", "archived": archived})
                continue
            for owner_id in sorted(missing):
                try:
                    rows.append(await client.get(f"{path}/{owner_id}", {"archived": archived}))
                except ConnectorContentError:
                    continue
    except ConnectorPermissionError:
        return {}
    names: dict[str, str] = {}
    for row in rows:
        name = " ".join(filter(None, (row.get("firstName"), row.get("lastName")))).strip()
        if name and str(row.get("id")) in wanted:
            names[str(row["id"])] = name
    return names


async def read_records(
    client: HubSpotClient,
    object_type: str,
    ids: list[str],
    *,
    extras: tuple[str, ...],
    include_notes: bool,
) -> list[tuple[dict[str, Any], str]]:
    """Each record that still exists, with its document text."""
    if not ids:
        return []
    definitions = await property_definitions(client, object_type, extras)
    spec = SPECS[object_type]
    properties = list(
        dict.fromkeys(
            (spec.title_property, spec.body_property, *spec.properties, *extras, *_ALWAYS)
        )
    )
    records = await batch_read(client, object_type, ids, properties)
    notes_of: dict[str, list[str]] = {}
    notes: dict[str, dict[str, Any]] = {}
    if include_notes and records:
        notes_of = await associated_ids(
            client, object_type, "notes", [str(row["id"]) for row in records]
        )
        notes_of = {key: value[-MAX_NOTES:] for key, value in notes_of.items()}
        wanted = sorted({note for value in notes_of.values() for note in value}, key=int)
        notes = {
            str(row["id"]): row
            for row in await batch_read(client, "notes", wanted, _NOTE_PROPERTIES)
        }
    owners = await owner_names(
        client,
        {
            str((row.get("properties") or {}).get("hubspot_owner_id") or "")
            for row in (*records, *notes.values())
        },
    )
    return [
        (
            record,
            render_record(
                object_type,
                record,
                definitions=definitions,
                extras=extras,
                owners=owners,
                notes=[notes[i] for i in notes_of.get(str(record["id"]), []) if i in notes],
            ),
        )
        for record in records
    ]
