"""Typed building blocks of the portability registry (R17-01).

One ``TableEntry`` per ORM table says how the table travels in an organization archive.
Columns that are not listed in ``columns`` default to ``export``; secret-looking columns
must be ruled explicitly (enforced by ``tests/test_portability_registry.py``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class Scope(StrEnum):
    TENANT = "tenant"
    TENANT_CHILD = "tenant_child"
    IDENTITY = "identity"
    INSTANCE = "instance"
    EPHEMERAL = "ephemeral"


class Policy(StrEnum):
    EXPORT = "export"
    SKIP = "skip"
    REFERENCE_ONLY = "reference_only"


class RuleKind(StrEnum):
    EXPORT = "export"
    REDACT = "redact"  # replaced by a fixed placeholder (column is NOT NULL)
    REISSUE = "reissue"  # importer generates a fresh value (tokens, hashes)
    DROP = "drop"  # omitted from the archive (column is nullable or has a default)
    REMAP_USER = "remap_user"  # user id translated through the identity map (R17-08)
    OBJECT_REF = "object_ref"  # points at a stored object, rewritten to the target store
    JSON_REFS = "json_refs"  # IDs live at JSON paths inside the column
    TARGET_ORG = "target_org"  # nullable organization_id, set to the new org on import


@dataclass(frozen=True, slots=True)
class JsonRef:
    """A path inside a JSON column that holds IDs of ``target_table`` rows."""

    path: str
    target_table: str


@dataclass(frozen=True, slots=True)
class ColumnRule:
    kind: RuleKind
    reason: str = ""
    json_refs: tuple[JsonRef, ...] = ()
    nullable_on_import: bool = False


@dataclass(frozen=True, slots=True)
class ParentHop:
    """One join step: ``fk_column`` on the current table points at ``parent_table``."""

    fk_column: str
    parent_table: str


@dataclass(frozen=True, slots=True)
class MembershipVia:
    """Identity rows are exported only when ``table.column`` points at them.

    ``table`` must be an exported, organization-scoped table (``organization_members``);
    ``column`` is its foreign key to the identity table. Only rows referenced by the
    exported organization's rows travel, never other organizations' users.
    """

    table: str
    column: str


# Value types a post-import override may set.
OverrideValue = str | bool


@dataclass(frozen=True, slots=True)
class TableEntry:
    """How one table travels.

    ``status_override``: columns the importer must force to these values on every imported
    row, after the row is inserted, because the row's secret was redacted or reissued (the
    row must not look usable). Applies after ``columns`` rules; never conflicts with them.
    ``via``: membership scope, required for exported identity tables without a usable
    ``organization_id`` column.
    """

    table: str
    scope: Scope
    policy: Policy
    parent: tuple[ParentHop, ...] = ()
    columns: Mapping[str, ColumnRule] = MappingProxyType({})
    note: str = ""
    via: MembershipVia | None = None
    status_override: Mapping[str, OverrideValue] = MappingProxyType({})

    def rule_for(self, column: str) -> ColumnRule:
        return self.columns.get(column, EXPORT_RULE)


EXPORT_RULE = ColumnRule(RuleKind.EXPORT)


def drop(reason: str) -> ColumnRule:
    return ColumnRule(RuleKind.DROP, reason)


def redact(reason: str) -> ColumnRule:
    return ColumnRule(RuleKind.REDACT, reason)


def reissue(reason: str) -> ColumnRule:
    return ColumnRule(RuleKind.REISSUE, reason)


def target_org(reason: str = "home organization, set to the target org on import") -> ColumnRule:
    return ColumnRule(RuleKind.TARGET_ORG, reason)


def object_ref(reason: str = "stored object, copied and rewritten on import") -> ColumnRule:
    return ColumnRule(RuleKind.OBJECT_REF, reason)


def json_refs(*refs: tuple[str, str]) -> ColumnRule:
    return ColumnRule(RuleKind.JSON_REFS, json_refs=tuple(JsonRef(p, t) for p, t in refs))


def _build(
    table: str,
    scope: Scope,
    policy: Policy,
    *,
    parent: tuple[tuple[str, str], ...] = (),
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
    via: MembershipVia | None = None,
    status_override: Mapping[str, OverrideValue] | None = None,
) -> TableEntry:
    columns: dict[str, ColumnRule] = {c: ColumnRule(RuleKind.REMAP_USER) for c in users}
    columns.update(rules or {})
    return TableEntry(
        table=table,
        scope=scope,
        policy=policy,
        parent=tuple(ParentHop(fk, target) for fk, target in parent),
        columns=MappingProxyType(columns),
        note=note,
        via=via,
        status_override=MappingProxyType(dict(status_override or {})),
    )


def tenant(
    table: str,
    *,
    policy: Policy = Policy.EXPORT,
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
    status_override: Mapping[str, OverrideValue] | None = None,
) -> TableEntry:
    return _build(
        table,
        Scope.TENANT,
        policy,
        users=users,
        rules=rules,
        note=note,
        status_override=status_override,
    )


def child(
    table: str,
    parent: tuple[tuple[str, str], ...],
    *,
    policy: Policy = Policy.EXPORT,
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
) -> TableEntry:
    return _build(
        table, Scope.TENANT_CHILD, policy, parent=parent, users=users, rules=rules, note=note
    )


def identity(
    table: str,
    *,
    policy: Policy = Policy.EXPORT,
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
    via: MembershipVia | None = None,
    status_override: Mapping[str, OverrideValue] | None = None,
) -> TableEntry:
    return _build(
        table,
        Scope.IDENTITY,
        policy,
        users=users,
        rules=rules,
        note=note,
        via=via,
        status_override=status_override,
    )


def instance(
    table: str,
    *,
    policy: Policy = Policy.SKIP,
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
) -> TableEntry:
    return _build(table, Scope.INSTANCE, policy, users=users, rules=rules, note=note)


def ephemeral(
    table: str,
    *,
    users: tuple[str, ...] = (),
    rules: Mapping[str, ColumnRule] | None = None,
    note: str = "",
) -> TableEntry:
    return _build(table, Scope.EPHEMERAL, Policy.SKIP, users=users, rules=rules, note=note)
