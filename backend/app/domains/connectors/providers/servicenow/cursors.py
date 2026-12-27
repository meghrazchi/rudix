"""The sync cursor: where a pass stands, and what the next delta needs.

Every cursor of a full pass holds ``started_at`` and ``scope``, because the engine keeps the
cursor of the last page request. A finished delta leaves the same two values.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.servicenow.query import parse_time
from app.domains.connectors.providers.servicenow.walker import Position
from app.domains.connectors.services.provider_adapter import ConnectorContentError

FULL = "full"
DELTA = "delta"
DONE = "done"


@dataclass(frozen=True)
class PassState:
    mode: str
    # Start of this pass (UTC), the lower bound of the next delta.
    started_at: str
    # Digest of the settings and of what is known about knowledge bases.
    scope: str
    # Oldest ticket update to keep.
    history_from: str = ""
    # Delta: lower bound of changes; empty reads everything again.
    since: str = ""
    step: int = 0
    position: Position | None = None

    def to_cursor(self) -> dict[str, Any]:
        cursor: dict[str, Any] = {
            "mode": self.mode,
            "started_at": self.started_at,
            "scope": self.scope,
            "history_from": self.history_from,
            "since": self.since,
            "step": self.step,
        }
        if self.position is not None:
            cursor["position"] = [self.position.time, self.position.sys_id, self.position.pending]
        return cursor


def read_cursor(cursor: dict[str, Any]) -> PassState | None:
    """None for a cursor that is empty or not ours: the pass then reads everything."""
    if cursor.get("mode") not in (FULL, DELTA, DONE):
        return None
    try:
        raw = cursor.get("position")
        position = Position(str(raw[0]), str(raw[1]), pending=bool(raw[2])) if raw else None
        state = PassState(
            mode=cursor["mode"],
            started_at=cursor["started_at"],
            scope=cursor["scope"],
            history_from=cursor["history_from"],
            since=cursor["since"],
            step=int(cursor["step"]),
            position=position,
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ConnectorContentError("The stored ServiceNow cursor is not valid") from exc
    parse_time(state.started_at)
    return state
