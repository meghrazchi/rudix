"""Pure functions: Zoom recordings to ``NormalizedExternalItem`` and text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.zoom.transcript import vtt_to_text
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.metadata import build_metadata
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "zoom"
RECORDINGS_PAGE = "https://zoom.us/recording"
_MY_NOTES = "96"
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)


def meeting_uuid(meeting: Mapping[str, Any]) -> str:
    uuid = meeting.get("uuid")
    if not isinstance(uuid, str) or not uuid.strip():
        raise ConnectorProviderUnavailableError("Zoom sent a recording without an id.")
    return uuid


def transcript_files(meeting: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The finished transcripts, one per part of the recording, in order."""
    if str(meeting.get("type")) == _MY_NOTES:
        return []
    files = [
        file
        for file in meeting.get("recording_files") or []
        if isinstance(file, dict)
        and file.get("file_type") == "TRANSCRIPT"
        and file.get("status") in (None, "completed")
    ]
    return sorted(files, key=lambda f: (str(f.get("recording_start")), str(f.get("id"))))


def _title(meeting: Mapping[str, Any]) -> str:
    return str(meeting.get("topic") or "").strip()[:1024] or "Zoom meeting"


def _started(meeting: Mapping[str, Any]) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(meeting.get("start_time") or ""))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _link(meeting: Mapping[str, Any]) -> str:
    """Zoom's own link to the recording, never with its passcode."""
    link = str(meeting.get("share_url") or "").split("?")[0]
    try:
        parts = urlsplit(link)
    except ValueError:
        return RECORDINGS_PAGE
    at_zoom = parts.netloc == "zoom.us" or parts.netloc.endswith(".zoom.us")
    if parts.scheme != "https" or not at_zoom or "@" in parts.netloc or len(link) > 2048:
        return RECORDINGS_PAGE
    return link


def content_hash(meeting: Mapping[str, Any], files: Sequence[Mapping[str, Any]]) -> str:
    """Of what the document is made of. Zoom has no checksum, so files count by id and size."""
    return hash_dict(
        {
            "title": _title(meeting),
            "start": str(_started(meeting)),
            "files": [
                [file.get("id"), file.get("file_size"), file.get("recording_start")]
                for file in files
            ],
        }
    )


def normalize(
    meeting: Mapping[str, Any],
    files: Sequence[Mapping[str, Any]],
    *,
    organization_id: UUID,
    connection_id: UUID,
    access: ItemAccess,
) -> NormalizedExternalItem:
    """One meeting with its transcripts. Meeting number and passcode are left out."""
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=meeting_uuid(meeting),
        item_type=ExternalItemType.record,
        title=_title(meeting),
        source_url=_link(meeting),
        content_hash=content_hash(meeting, files),
        updated_at=_started(meeting) or _NO_TIME,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata=build_metadata(
            duration_minutes=meeting.get("duration"), transcript_parts=len(files)
        ),
        access=access,
    )


def document_text(meeting: Mapping[str, Any], parts: Sequence[str]) -> str | None:
    """The document of a meeting from its WebVTT files; None when nobody spoke."""
    texts = [vtt_to_text(part) for part in parts]
    if not any(texts):
        return None
    if len(texts) > 1:
        # The times start again in every part.
        texts = [f"Part {number}\n\n{text}" for number, text in enumerate(texts, 1) if text]
    started = _started(meeting)
    date = started.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if started else None
    return render_document(_title(meeting), fields={"Meeting date": date}, body="\n\n".join(texts))
