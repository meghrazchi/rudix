"""Export options and the history filters they imply (R17-04).

``full`` mode has no row caps. The only ways to narrow an archive are the optional filters
below; any of them marks the archive partial in the manifest so an importer knows rows are
missing on purpose.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from app.domains.portability.archive.encoding import format_datetime

# History tables a date range applies to, with their timestamp column. Children selected
# through these parents (citations through chat messages) follow the same range.
HISTORY_DATE_COLUMNS: Final[dict[str, tuple[str, str]]] = {
    "chat_messages": ("chat", "created_at"),
    "message_feedback": ("chat", "created_at"),
    "usage_events": ("usage", "created_at"),
    "audit_logs": ("audit", "created_at"),
}
# Result tables dropped by ``exclude_evaluation_results`` (definitions and runs stay).
EVALUATION_RESULT_TABLES: Final[frozenset[str]] = frozenset(
    {"evaluation_results", "safety_eval_results"}
)


@dataclass(frozen=True, slots=True)
class ExportOptions:
    strict: bool = False
    freeze: bool = False
    include_objects: bool = True
    include_vectors: bool = True
    include_graph: bool = True
    exclude_evaluation_results: bool = False
    date_from: datetime | None = None
    date_to: datetime | None = None
    # Which history groups the date range applies to: any of chat, usage, audit.
    date_scopes: frozenset[str] = frozenset({"chat", "usage", "audit"})

    @property
    def has_date_filter(self) -> bool:
        return self.date_from is not None or self.date_to is not None

    @property
    def partial(self) -> bool:
        return self.has_date_filter or self.exclude_evaluation_results

    def filters(self) -> dict[str, Any]:
        """The manifest ``options.filters`` document (empty for a complete archive)."""
        out: dict[str, Any] = {}
        if self.has_date_filter:
            out["date_range"] = {
                "from": format_datetime(self.date_from) if self.date_from else None,
                "to": format_datetime(self.date_to) if self.date_to else None,
                "scopes": sorted(self.date_scopes),
                "tables": sorted(
                    table
                    for table, (scope, _col) in HISTORY_DATE_COLUMNS.items()
                    if scope in self.date_scopes
                ),
            }
        if self.exclude_evaluation_results:
            out["excluded_tables"] = sorted(EVALUATION_RESULT_TABLES)
        return out

    def excluded_tables(self) -> frozenset[str]:
        return EVALUATION_RESULT_TABLES if self.exclude_evaluation_results else frozenset()


def options_from_parameters(parameters: dict[str, Any]) -> ExportOptions:
    """Rebuild options from the job's stored ``parameters`` (JSON, no secrets)."""

    def when(name: str) -> datetime | None:
        raw = parameters.get(name)
        return datetime.fromisoformat(raw) if isinstance(raw, str) and raw else None

    scopes = parameters.get("date_scopes")
    return ExportOptions(
        strict=bool(parameters.get("strict", False)),
        freeze=bool(parameters.get("freeze", False)),
        include_objects=bool(parameters.get("include_objects", True)),
        include_vectors=bool(parameters.get("include_vectors", True)),
        include_graph=bool(parameters.get("include_graph", True)),
        exclude_evaluation_results=bool(parameters.get("exclude_evaluation_results", False)),
        date_from=when("date_from"),
        date_to=when("date_to"),
        date_scopes=(
            frozenset(str(s) for s in scopes)
            if isinstance(scopes, list)
            else frozenset({"chat", "usage", "audit"})
        ),
    )
