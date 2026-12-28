"""The settings of one connection."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.workers.base_task import PermanentTaskError

BASE_TYPES = ("product", "component", "feature", "subfeature")
PLANNING_TYPES = ("objective", "keyResult", "initiative", "releaseGroup", "release")
NOTE = "note"


@dataclass(frozen=True)
class Settings:
    include_notes: bool = False
    include_planning: bool = True
    include_archived: bool = False

    @property
    def entity_types(self) -> tuple[str, ...]:
        return BASE_TYPES + (PLANNING_TYPES if self.include_planning else ())

    def chosen(self) -> str:
        """Names what is synced: a position in one listing is worthless in another."""
        return f"{self.include_notes:d}{self.include_planning:d}{self.include_archived:d}"


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    values: dict[str, bool] = {}
    for name, default in (
        ("include_notes", False),
        ("include_planning", True),
        ("include_archived", False),
    ):
        value = credential.get(name, default)
        if not isinstance(value, bool):
            raise PermanentTaskError(f"The Productboard setting {name} must be on or off.")
        values[name] = value
    return Settings(**values)
