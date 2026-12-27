"""DocuSign JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.docusign.registration import GUID_PATTERN, PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

ENVELOPE_PREFIX = "envelope:"
DOCUMENT_PREFIX = "document:"
NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
_ITEM_ID = re.compile(rf"(?:envelope:({GUID_PATTERN})|document:({GUID_PATTERN}):([0-9]{{1,20}}))")
_ROLES = {
    "signers": "signer",
    "inPersonSigners": "in-person signer",
    "carbonCopies": "copy",
    "certifiedDeliveries": "certified delivery",
    "agents": "agent",
    "editors": "editor",
    "intermediaries": "intermediary",
    "notaries": "notary",
    "witnesses": "witness",
    "seals": "electronic seal",
}


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class ItemRef:
    envelope_id: str
    # None for the envelope itself.
    document_id: str | None = None


def parse_item_id(value: str) -> ItemRef | None:
    match = _ITEM_ID.fullmatch(value)
    if match is None:
        return None
    return ItemRef(match[1] or match[2], match[3])


def envelope_id_of(envelope: Mapping[str, Any]) -> str:
    value = str(envelope.get("envelopeId") or "").lower()
    if re.fullmatch(GUID_PATTERN, value) is None:
        raise ConnectorProviderUnavailableError("DocuSign sent an envelope without a valid ID")
    return value


def timestamp(value: object) -> datetime:
    """A time of DocuSign; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return NO_TIME
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def is_completed(envelope: Mapping[str, Any]) -> bool:
    status = envelope.get("status")
    if not isinstance(status, str) or not status:
        # Taken for "not completed", it would remove a contract that is still there.
        raise ConnectorProviderUnavailableError("DocuSign sent an envelope without a status")
    return status.lower() == "completed"


def is_trashed(envelope: Mapping[str, Any]) -> bool:
    """It is in the recycle bin and in no other folder."""
    folders = envelope.get("folders")
    return (
        isinstance(folders, list)
        and bool(folders)
        and all(isinstance(f, dict) and f.get("type") == "recyclebin" for f in folders)
    )


def _purged(envelope: Mapping[str, Any]) -> str:
    state = str(envelope.get("purgeState") or "").lower()
    return state if state.endswith("_purged") else ""


def is_live(envelope: Mapping[str, Any]) -> bool:
    """Completed, not deleted, and its details not purged."""
    return (
        is_completed(envelope) and not is_trashed(envelope) and "metadata" not in _purged(envelope)
    )


def documents_of(envelope: Mapping[str, Any]) -> dict[str, Mapping[str, Any]] | None:
    """The signed documents by id, without the certificate; None when DocuSign names none."""
    if _purged(envelope):
        return {}
    listed = envelope.get("envelopeDocuments")
    if not isinstance(listed, list):
        return None
    return {
        str(entry["documentId"]): entry
        for entry in listed
        if isinstance(entry, dict)
        and re.fullmatch(r"[0-9]{1,20}", str(entry.get("documentId")))
        and entry.get("type") in (None, "content")
    }


def _line(value: object) -> str:
    return " ".join(str(value or "").split())


def _title(value: object, fallback: str) -> str:
    return _line(value)[:1024] or fallback


def envelope_title(envelope: Mapping[str, Any]) -> str:
    return _title(envelope.get("emailSubject"), f"Envelope {envelope_id_of(envelope)[:8]}")


def _day(value: object) -> str | None:
    moment = timestamp(value)
    return None if moment == NO_TIME else moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _parties(recipients: Mapping[str, Any]) -> list[str]:
    found: list[tuple[int, str]] = []
    for group, role in _ROLES.items():
        for entry in recipients.get(group) or []:
            if not isinstance(entry, dict):
                continue
            name = _line(entry.get("signerName") or entry.get("name")) or "Unnamed"
            order = str(entry.get("routingOrder"))
            found.append((int(order) if order.isdecimal() else 0, f"- {name} ({role})"))
    return [line for _, line in sorted(found)]


def envelope_text(envelope: Mapping[str, Any], recipients: Mapping[str, Any] | None) -> str:
    """Subject, status, dates, and the parties by name; no addresses."""
    sender = envelope.get("sender")
    parties = _parties(recipients or {})
    return render_document(
        envelope_title(envelope),
        fields={
            "Status": "Completed",
            "Sender": _line(sender.get("userName")) if isinstance(sender, dict) else None,
            "Sent": _day(envelope.get("sentDateTime")),
            "Completed": _day(envelope.get("completedDateTime")),
        },
        body="\n".join(["Parties:", *parties]) if parties else "",
    )


def _item(
    scope: Scope,
    envelope: Mapping[str, Any],
    access: ItemAccess,
    *,
    provider_item_id: str,
    item_type: ExternalItemType,
    title: str,
    content: str,
    mime_type: str,
    parent: str | None = None,
) -> NormalizedExternalItem:
    completed = envelope.get("completedDateTime") or envelope.get("statusChangedDateTime")
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=provider_item_id,
        provider_parent_id=parent,
        item_type=item_type,
        title=title,
        source_url=f"https://app.docusign.com/documents/details/{envelope_id_of(envelope)}",
        content_hash=hash_text(content),
        updated_at=timestamp(completed),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata={"status": "completed"},
        access=access,
    )


def envelope_items(
    scope: Scope, envelope: Mapping[str, Any], text: str, access: ItemAccess
) -> list[NormalizedExternalItem]:
    """The envelope's record and one item per document."""
    envelope_id = envelope_id_of(envelope)
    record_id = f"{ENVELOPE_PREFIX}{envelope_id}"
    items = [
        _item(
            scope,
            envelope,
            access,
            provider_item_id=record_id,
            item_type=ExternalItemType.record,
            title=envelope_title(envelope),
            content=text,
            mime_type="text/plain",
        )
    ]
    for document_id, entry in (documents_of(envelope) or {}).items():
        items.append(
            _item(
                scope,
                envelope,
                access,
                provider_item_id=f"{DOCUMENT_PREFIX}{envelope_id}:{document_id}",
                item_type=ExternalItemType.cloud_file,
                title=_title(entry.get("name"), f"Document {document_id}"),
                # A completed envelope cannot be edited; its bytes change only when it is
                # completed again.
                content=f"{envelope_id}:{document_id}:{envelope.get('completedDateTime')}",
                mime_type="application/pdf",
                parent=record_id,
            )
        )
    return items
