"""Lookup and iteration helpers over the portability registry (R17-01)."""

from __future__ import annotations

from collections.abc import Iterator

from app.domains.portability.registry.entries_agents import AGENTS
from app.domains.portability.registry.entries_connectors import CONNECTORS
from app.domains.portability.registry.entries_content import CONTENT
from app.domains.portability.registry.entries_evaluation import EVALUATION
from app.domains.portability.registry.entries_governance import GOVERNANCE
from app.domains.portability.registry.entries_special import SPECIAL
from app.domains.portability.registry.model import Policy, TableEntry

_ALL: tuple[TableEntry, ...] = (
    *CONTENT,
    *EVALUATION,
    *AGENTS,
    *GOVERNANCE,
    *CONNECTORS,
    *SPECIAL,
)
_BY_TABLE: dict[str, TableEntry] = {entry.table: entry for entry in _ALL}
if len(_BY_TABLE) != len(_ALL):  # pragma: no cover - guarded by the registry test
    raise RuntimeError("duplicate table in the portability registry")


def get_entry(table: str) -> TableEntry:
    """Return the entry for ``table`` or raise ``KeyError`` (an unclassified table)."""
    return _BY_TABLE[table]


def iter_entries() -> Iterator[TableEntry]:
    """Every entry, sorted by table name."""
    for name in sorted(_BY_TABLE):
        yield _BY_TABLE[name]


def table_names() -> frozenset[str]:
    return frozenset(_BY_TABLE)


def exported_tables() -> list[str]:
    """Names of tables whose rows go into an archive, sorted."""
    return [e.table for e in iter_entries() if e.policy is Policy.EXPORT]
