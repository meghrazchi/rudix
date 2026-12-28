"""Pure functions: Gong calls and transcripts to ``NormalizedExternalItem`` and text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.gong.access import call_access, user_id_of
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.metadata import build_metadata
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "gong"
_NO_TIME = datetime(1970, 1, 1, tzinfo=UTC)
# Gong's code for "not enough speech": there will be no transcript.
_NO_SPEECH = "zxx"
# A long monologue starts a new paragraph after about this many characters.
_TURN_LENGTH = 1000
_MAX_PARTIES = 100


def call_id(call: Mapping[str, Any]) -> str:
    meta = call.get("metaData")
    found = user_id_of(meta.get("id")) if isinstance(meta, dict) else None
    if found is None:
        raise ConnectorProviderUnavailableError("Gong sent a call without an id.")
    return found


def has_speech(call: Mapping[str, Any]) -> bool:
    call_id(call)  # an entry without an id is no call at all
    return bool(call["metaData"].get("language") != _NO_SPEECH)


def started(call: Mapping[str, Any]) -> datetime | None:
    meta = call["metaData"]
    try:
        moment = datetime.fromisoformat(str(meta.get("started") or meta.get("scheduled") or ""))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)


def _title(call: Mapping[str, Any]) -> str:
    return str(call["metaData"].get("title") or "").strip()[:1024] or "Gong call"


def _minutes(call: Mapping[str, Any]) -> int | None:
    seconds = call["metaData"].get("duration")
    return max(1, round(seconds / 60)) if isinstance(seconds, int) and seconds > 0 else None


def _link(call: Mapping[str, Any]) -> str:
    link = str(call["metaData"].get("url") or "")
    try:
        parts = urlsplit(link)
    except ValueError:
        parts = urlsplit("")
    at_gong = parts.netloc == "gong.io" or parts.netloc.endswith(".gong.io")
    if parts.scheme != "https" or not at_gong or "@" in parts.netloc or len(link) > 2048:
        return f"https://app.gong.io/call?id={call_id(call)}"
    return link


def _parties(call: Mapping[str, Any]) -> list[dict[str, Any]]:
    parties = call.get("parties")
    rows = [p for p in parties if isinstance(p, dict)] if isinstance(parties, list) else []
    return sorted(rows, key=lambda p: (str(p.get("name") or ""), str(p.get("id") or "")))


def _name(party: Mapping[str, Any]) -> str:
    return " ".join(str(party.get("name") or "").split())[:200]


def participants(call: Mapping[str, Any]) -> list[str]:
    """``Name (call owner, internal, job title)``. Addresses and numbers are left out."""
    owner = user_id_of(call["metaData"].get("primaryUserId"))
    lines = []
    for party in _parties(call):
        if not (name := _name(party)):
            continue
        roles = ["call owner"] if owner and party.get("userId") == owner else []
        if party.get("affiliation") in ("Internal", "External"):
            roles.append(str(party["affiliation"]).lower())
        if title := " ".join(str(party.get("title") or "").split())[:200]:
            roles.append(title)
        lines.append(f"{name} ({', '.join(roles)})" if roles else name)
    return lines[:_MAX_PARTIES]


def _speakers(call: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(party["speakerId"]): name
        for party in _parties(call)
        if party.get("speakerId") and (name := _name(party))
    }


def content_hash(call: Mapping[str, Any]) -> str:
    """Of what the document is made of. Gong says nothing about the transcript in the list; a
    trimmed call has another duration, and one transcribed again another language."""
    return hash_dict(
        {
            "title": _title(call),
            "start": str(started(call)),
            "duration": call["metaData"].get("duration"),
            "language": call["metaData"].get("language"),
            "participants": participants(call),
            "speakers": _speakers(call),
        }
    )


def normalize(
    call: Mapping[str, Any], *, workspace: str, organization_id: UUID, connection_id: UUID
) -> NormalizedExternalItem:
    access = call_access(call, workspace)
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=call_id(call),
        item_type=ExternalItemType.record,
        title=_title(call),
        source_url=_link(call),
        content_hash=content_hash(call),
        updated_at=started(call) or _NO_TIME,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata=build_metadata(duration_minutes=_minutes(call)),
        access=access,
    )


def document_text(call: Mapping[str, Any], transcript: Mapping[str, Any]) -> str | None:
    """The document of a call; None when nobody spoke."""
    body = _turns(transcript, _speakers(call))
    if not body:
        return None
    moment, minutes = started(call), _minutes(call)
    return render_document(
        _title(call),
        fields={
            "Call date": moment.strftime("%Y-%m-%d %H:%M UTC") if moment else None,
            "Duration": f"{minutes} min" if minutes else None,
            "Participants": "; ".join(participants(call)),
        },
        body=body,
    )


def _turns(transcript: Mapping[str, Any], names: Mapping[str, str]) -> str:
    """One paragraph per speaker turn: ``[HH:MM:SS] Name: words``."""
    turns: list[tuple[str, str, list[str]]] = []
    strangers: dict[str, str] = {}
    for speaker, start, words in _sentences(transcript):
        name = names.get(speaker) or strangers.setdefault(speaker, f"Speaker {len(strangers) + 1}")
        if turns and turns[-1][1] == name and sum(map(len, turns[-1][2])) < _TURN_LENGTH:
            turns[-1][2].append(words)
        else:
            turns.append((_clock(start), name, [words]))
    return "\n\n".join(f"[{at}] {name}: {' '.join(words)}" for at, name, words in turns)


def _sentences(transcript: Mapping[str, Any]) -> Sequence[tuple[str, int, str]]:
    """(speaker, start in milliseconds, words), in the order of the call."""
    found = []
    monologues = transcript.get("transcript")
    for monologue in monologues if isinstance(monologues, list) else ():
        for sentence in monologue.get("sentences") or ():
            words = " ".join(str(sentence.get("text") or "").split())
            start = sentence.get("start")
            if words:
                at = start if isinstance(start, int) else 0
                found.append((str(monologue.get("speakerId") or ""), at, words))
    return sorted(found, key=lambda sentence: sentence[1])


def _clock(milliseconds: int) -> str:
    minutes, seconds = divmod(milliseconds // 1000, 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{seconds:02d}"
