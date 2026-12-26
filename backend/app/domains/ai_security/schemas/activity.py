"""What an emitter may say about one action (R19-02).

``extra="forbid"`` and the field types keep content out by construction: every field is an
id, a count, a timestamp, or a fixed word. The three free strings (``idempotency_key``,
``tool_name``, ``destination_id``) only accept identifier characters, so no sentence fits.
"""

from __future__ import annotations

import hashlib
import re
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.models.ai_activity import (
    ActivityKind,
    ActivityOutcome,
    ActivitySurface,
    AudienceKind,
    DestinationType,
)

IDENTIFIER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:@/+=-]*$"
_IDENTIFIER = re.compile(IDENTIFIER_PATTERN)
MAX_DOCUMENT_IDS = 500
MAX_EVENTS_PER_BATCH = 8
MAX_TOPIC_IDS = 100


def safe_identifier(value: str, *, max_length: int) -> str:
    """``value`` when it is a plain identifier, else a digest of it."""
    if len(value) <= max_length and _IDENTIFIER.match(value):
        return value
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


class ActivityEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    idempotency_key: str = Field(min_length=1, max_length=128, pattern=IDENTIFIER_PATTERN)
    occurred_at: AwareDatetime
    surface: ActivitySurface
    kind: ActivityKind
    outcome: ActivityOutcome = ActivityOutcome.succeeded
    actor_user_id: UUID | None = None
    agent_run_id: UUID | None = None
    chat_session_id: UUID | None = None
    chat_message_id: UUID | None = None
    tool_name: str | None = Field(default=None, max_length=120, pattern=IDENTIFIER_PATTERN)
    destination_type: DestinationType | None = None
    destination_id: str | None = Field(default=None, max_length=255, pattern=IDENTIFIER_PATTERN)
    audience_kind: AudienceKind | None = None
    audience_size: int | None = Field(default=None, ge=0)
    document_ids: list[UUID] = Field(default_factory=list, max_length=MAX_DOCUMENT_IDS)
    document_count: int = Field(default=0, ge=0)
    # Restricted topics the answer guard found (detector ids): the refused text is stored
    # nowhere, so the worker could not find them again.
    restricted_topic_ids: list[UUID] = Field(default_factory=list, max_length=MAX_TOPIC_IDS)
    high_confidence_topic_ids: list[UUID] = Field(default_factory=list, max_length=MAX_TOPIC_IDS)
    # Findings the outbound guard counted in the outgoing text; ``None``: not checked.
    output_finding_count: int | None = Field(default=None, ge=0)

    def with_findings_of(self, checked: ActivityEventPayload | None) -> ActivityEventPayload:
        """This event with what the outbound guard found in the same content."""
        if checked is None:
            return self
        update: dict[str, object] = {"output_finding_count": checked.output_finding_count}
        for name in ("restricted_topic_ids", "high_confidence_topic_ids"):
            both = dict.fromkeys([*getattr(self, name), *getattr(checked, name)])
            update[name] = list(both)[:MAX_TOPIC_IDS]
        return self.model_copy(update=update)


class ActivityBatch(BaseModel):
    """The events of one user action; one outbox row."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    events: list[ActivityEventPayload] = Field(min_length=1, max_length=MAX_EVENTS_PER_BATCH)


def as_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


def bounded_documents(values: object, *, limit: int) -> tuple[list[UUID], int]:
    """``(first `limit` distinct ids, number of distinct ids)`` of an iterable of ids."""
    seen: dict[UUID, None] = {}
    for value in values if isinstance(values, list | tuple | set | frozenset) else ():
        parsed = as_uuid(value)
        if parsed is not None:
            seen.setdefault(parsed)
    return list(seen)[:limit], len(seen)
