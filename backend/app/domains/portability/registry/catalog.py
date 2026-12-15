"""Lookup, iteration and load-order helpers over the portability registry (R17-01)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping

from app.domains.portability.registry.entries_agents import AGENTS
from app.domains.portability.registry.entries_connectors import CONNECTORS
from app.domains.portability.registry.entries_content import CONTENT
from app.domains.portability.registry.entries_evaluation import EVALUATION
from app.domains.portability.registry.entries_governance import GOVERNANCE
from app.domains.portability.registry.entries_special import SPECIAL
from app.domains.portability.registry.model import Policy, TableEntry

# Column names that look like secrets. A match must be ruled drop/redact/reissue unless the
# exact column name is in ``NON_SECRET_COLUMNS`` (reviewed: counters, content digests, keys
# that name a setting rather than hold a secret).
SECRET_COLUMN_PATTERN = re.compile(
    r"hash|token|secret|password|credential|passphrase|encrypted|fingerprint|cipher|"
    r"signature|key|last4|hint|verification|recovery"
)

NON_SECRET_COLUMNS: frozenset[str] = frozenset(
    {
        "token_count",
        "token_input_count",
        "token_output_count",
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "max_tokens",
        "max_total_tokens",
        "chunk_hash",
        "content_hash",
        "extraction_hash",
        "mention_hash",
        "acl_hash",
        "idempotency_key",
        "idempotency_key_hash",
        "dedupe_key",
        "plan_key",
        "permission_key",
        "feature_key",
        "template_key",
        "model_profile_key",
        "fallback_provider_key",
        "provider_key",
        "step_key",
        "key",
        "own_keys_only",
        "credential_source",
        "credential_id",
        "grounded_verification_mode",
        "grounded_verification_threshold",
        "storage_object_key",
    }
)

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


def looks_secret(column: str) -> bool:
    return column not in NON_SECRET_COLUMNS and SECRET_COLUMN_PATTERN.search(column) is not None


def load_order(
    edges: Mapping[str, Iterable[str]],
    tables: Iterable[str] | None = None,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Topologically order tables so parents load before children.

    ``edges`` maps a table to the tables it has foreign keys to. Only ``tables`` (default:
    the exported tables) take part. Returns ``(order, back_edges)``; ``back_edges`` lists
    ``(child, parent)`` pairs that close a cycle or self reference. Those foreign keys must
    be loaded in two passes (insert with NULL, then update). Output is deterministic.
    """
    nodes = sorted(set(exported_tables() if tables is None else tables))
    members = set(nodes)
    deps = {n: sorted(set(edges.get(n, ())) & members) for n in nodes}
    order: list[str] = []
    back: list[tuple[str, str]] = []
    state: dict[str, int] = {}  # 1 = on the stack, 2 = done

    def visit(root: str) -> None:
        stack: list[tuple[str, Iterator[str]]] = [(root, iter(deps[root]))]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            for parent in it:
                if parent == node or state.get(parent) == 1:
                    back.append((node, parent))
                elif parent not in state:
                    state[parent] = 1
                    stack.append((parent, iter(deps[parent])))
                    break
            else:
                state[node] = 2
                order.append(node)
                stack.pop()

    for node in nodes:
        if node not in state:
            visit(node)
    return order, sorted(back)
