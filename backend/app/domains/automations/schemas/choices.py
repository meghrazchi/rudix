"""What a person chooses for an automation: where to look and when (AU-03).

Both are stored as JSON with IDs only. Every model refuses unknown fields.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domains.chat.schemas.chat import SourceScopeRequest
from app.models.automation import AutomationTrigger
from app.shared.scheduling import ScheduleTimeError, zone

Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ScheduleKind = Literal[
    "daily", "weekdays", "weekly", "monthly", "monthly_first", "on_change", "manual"
]
AtMost = Literal["hourly", "daily", "weekly"]
PlaceMode = Literal["all", "collections", "connections", "documents"]

GAP_MINUTES: dict[str, int] = {"hourly": 60, "daily": 1440, "weekly": 10_080}


class Place(BaseModel):
    """Where to look. It narrows what the owner may read and never adds to it."""

    model_config = ConfigDict(extra="forbid")

    mode: PlaceMode = "all"
    collection_ids: list[UUID] = Field(default_factory=list, max_length=50)
    connection_ids: list[UUID] = Field(default_factory=list, max_length=50)
    document_ids: list[UUID] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _matches_mode(self) -> Place:
        chosen = {
            "collections": self.collection_ids,
            "connections": self.connection_ids,
            "documents": self.document_ids,
        }
        if self.mode != "all" and not chosen[self.mode]:
            raise ValueError(f"choose at least one of {self.mode}")
        if any(ids for mode, ids in chosen.items() if mode != self.mode):
            raise ValueError("the chosen IDs do not fit the mode")
        return self

    def source_scope(self) -> SourceScopeRequest | None:
        """The chat scope of this place; ``None`` for all sources and for single documents."""
        if self.mode == "collections":
            return SourceScopeRequest(
                mode="collections", collection_ids=[str(i) for i in self.collection_ids]
            )
        if self.mode == "connections":
            return SourceScopeRequest(
                mode="connector_sources", connection_ids=[str(i) for i in self.connection_ids]
            )
        return None


class Schedule(BaseModel):
    """When to run, as the person says it. The cron text is made from it and never shown."""

    model_config = ConfigDict(extra="forbid")

    kind: ScheduleKind
    time: str = Field(default="08:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    weekday: Weekday | None = None
    # Later days do not exist in every month; "first Monday" is ``monthly_first``.
    day: int | None = Field(default=None, ge=1, le=28)
    at_most: AtMost = "daily"
    timezone: str = Field(default="UTC", max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            zone(value)
        except ScheduleTimeError as exc:
            raise ValueError("unknown time zone") from exc
        return value

    @model_validator(mode="after")
    def _complete(self) -> Schedule:
        if self.kind in ("weekly", "monthly_first") and self.weekday is None:
            raise ValueError("choose a weekday")
        if self.kind == "monthly" and self.day is None:
            raise ValueError("choose a day of the month")
        return self

    @property
    def trigger(self) -> AutomationTrigger:
        if self.kind == "on_change":
            return AutomationTrigger.event
        if self.kind == "manual":
            return AutomationTrigger.manual
        return AutomationTrigger.schedule

    @property
    def cron(self) -> str | None:
        """Five cron fields; ``None`` for a trigger that is not a clock time."""
        if self.trigger is not AutomationTrigger.schedule:
            return None
        hour, minute = (int(part) for part in self.time.split(":"))
        weekday = (self.weekday or "")[:3]
        rest = {
            "daily": "* * *",
            "weekdays": "* * mon-fri",
            "weekly": f"* * {weekday}",
            "monthly": f"{self.day} * *",
            "monthly_first": f"1-7 * {weekday}",
        }[self.kind]
        return f"{minute} {hour} {rest}"
