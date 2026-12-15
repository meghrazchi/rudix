"""Identifier mapping of an import: preserve or remap (R17-07).

``preserve`` keeps every archived id. ``remap`` replaces ids by ``uuid5(new_org, old_id)``, so
a retry maps the same row to the same new id and the mapping needs no stored table. The
organization id is never taken from the archive. Users go through the identity map (R17-08).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid5

from app.domains.portability.services.apply.jsonpaths import map_path


def parse_uuid(value: Any) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


class IdMapper:
    def __init__(self, mode: str, new_org: UUID, users: dict[UUID, UUID]) -> None:
        self.remap = mode == "remap"
        self.new_org = new_org
        self.users = users

    def row_id(self, value: Any) -> Any:
        """A primary key or a foreign key to another imported tenant table."""
        parsed = parse_uuid(value)
        if parsed is None or not self.remap:
            return value
        return uuid5(self.new_org, str(parsed))

    def user_id(self, value: Any) -> Any:
        parsed = parse_uuid(value)
        if parsed is None:
            return None
        return self.users.get(parsed)

    def any_id(self, value: str) -> str:
        """An id held in free-form data (graph properties, JSON): organization, user, row."""
        parsed = parse_uuid(value)
        if parsed is None:
            return value
        if str(parsed) == str(self.new_org):
            return value
        if parsed in self.users:
            return str(self.users[parsed])
        return str(self.row_id(parsed)) if self.remap else value

    def json_value(self, value: Any, path: str, target_table: str) -> Any:
        """Map the ids found at ``path`` of a JSON value (``target_table`` picks users)."""
        mapper: Callable[[Any], Any] = self._user_leaf if target_table == "users" else self._leaf
        if not self.remap and target_table != "users":
            return value
        data = json.loads(value) if isinstance(value, str) else value
        return map_path(data, path, mapper)

    def _leaf(self, value: Any) -> Any:
        return str(self.row_id(value)) if isinstance(value, str) else value

    def _user_leaf(self, value: Any) -> Any:
        mapped = self.user_id(value)
        return str(mapped) if mapped is not None else None
