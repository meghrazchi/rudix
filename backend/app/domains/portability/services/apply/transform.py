"""Column handling of one table while loading (R17-07, R17-08).

For every row of the archive: the organization column becomes the new organization (never the
archived value), user columns go through the identity map, primary and foreign keys follow the
id mode, object references are rewritten under the new organization, JSON id paths are mapped,
REISSUE columns get fresh values, and the registry status overrides are forced. Deferred
foreign keys (cycles) are inserted as NULL and returned as patches for the second pass.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import Column, Table

from app.core.logging import get_logger
from app.domains.ai_security.content.configs import checked_config
from app.domains.ai_security.errors import AiSecurityError
from app.domains.portability.registry import RuleKind, TableEntry
from app.domains.portability.services.apply import keys
from app.domains.portability.services.apply.ids import IdMapper, parse_uuid
from app.domains.portability.services.apply.reissue import fresh_value
from app.models.ai_content import ContentDetectorKind

_logger = get_logger("portability")
IMPORTED_MARK: dict[str, Any] = {"imported": True}
# Import-time overrides on top of the registry status overrides (same forced-after-insert rule).
EXTRA_OVERRIDES: dict[str, dict[str, Any]] = {
    "org_sso_configs": {"enabled": False},
    "org_scim_configs": {"enabled": False},
    "org_domain_verifications": {"status": "pending", "verified_at": None},
    "audit_logs": {"metadata": IMPORTED_MARK},
    "usage_events": {"metadata": IMPORTED_MARK},
}
SKIPPED_TABLES = frozenset({"organizations", "users"})


@dataclass(slots=True)
class Patch:
    table: str
    pk: Any
    column: str
    value: Any


@dataclass(slots=True)
class Transformed:
    rows: list[dict[str, Any]] = field(default_factory=list)
    patches: list[Patch] = field(default_factory=list)
    skipped: int = 0
    unmapped_users: int = 0
    unavailable_files: int = 0


@dataclass(slots=True)
class TransformContext:
    new_org: UUID
    ids: IdMapper
    fallback_user: UUID
    bucket: str
    remapped_tables: frozenset[str]
    dropped_users: frozenset[UUID] = frozenset()
    known_permissions: frozenset[str] = frozenset()
    known_flags: frozenset[str] = frozenset()
    seen_members: set[UUID] = field(default_factory=set)
    role_overrides: dict[UUID, str] = field(default_factory=dict)


RowFilter = Callable[[dict[str, Any], TransformContext], bool]
Handler = Callable[[Any, dict[str, Any], Transformed], Any]


def _keep_member(row: dict[str, Any], ctx: TransformContext) -> bool:
    old = parse_uuid(row.get("user_id"))
    if old is None or old in ctx.dropped_users:
        return False
    target = ctx.ids.user_id(old)
    if target is None or target in ctx.seen_members:
        return False
    ctx.seen_members.add(target)
    return True


FILTERS: dict[str, RowFilter] = {
    "organization_members": _keep_member,
    "custom_role_permissions": lambda row, ctx: str(row.get("permission")) in ctx.known_permissions,
    "org_feature_flag_overrides": lambda row, ctx: str(row.get("flag_name")) in ctx.known_flags,
}


def _member_role(row: dict[str, Any], ctx: TransformContext, out: Transformed) -> None:
    """The identity plan can lower a role (matched users) or set it (the new owner)."""
    forced = ctx.role_overrides.get(row["user_id"])
    if forced is not None:
        row["role"] = forced


def _unavailable_file(row: dict[str, Any], ctx: TransformContext, out: Transformed) -> None:
    """A document whose file cannot be carried over is marked failed, so nothing reindexes it."""
    if keys.is_unavailable(str(row.get("storage_object_key"))):
        row["status"] = "failed"
        row["error_message"] = keys.UNAVAILABLE_MESSAGE
        out.unavailable_files += 1


def _usable_detector(row: dict[str, Any], ctx: TransformContext, out: Transformed) -> None:
    """A detector whose configuration the API would refuse arrives switched off."""
    try:
        row["config"] = checked_config(ContentDetectorKind(row["kind"]), row["config"])
    except (AiSecurityError, KeyError, TypeError, ValueError) as exc:
        row["enabled"] = row["blocks_answers"] = False
        _logger.warning(
            "portability.import.content_detector_disabled",
            organization_id=str(ctx.new_org),
            detector_id=str(row.get("id")),
            error_type=type(exc).__name__,
        )


RowHook = Callable[[dict[str, Any], TransformContext, Transformed], None]
HOOKS: dict[str, RowHook] = {
    "organization_members": _member_role,
    "documents": _unavailable_file,
    "content_detectors": _usable_detector,
}


class TableTransformer:
    def __init__(
        self,
        table: Table,
        entry: TableEntry,
        ctx: TransformContext,
        deferred: frozenset[str] = frozenset(),
    ) -> None:
        self.table = table
        self.ctx = ctx
        self.deferred = deferred
        self.filter = FILTERS.get(table.name)
        self.hook = HOOKS.get(table.name)
        self.pk = [c.name for c in table.primary_key.columns]
        self.handlers: dict[str, Handler] = {}
        self.reissued: list[Column[Any]] = []
        # primary keys first: other handlers (object keys) read the remapped id of the row
        for column in sorted(table.columns, key=lambda c: not c.primary_key):
            rule = entry.rule_for(column.name)
            if rule.kind is RuleKind.REISSUE:
                self.reissued.append(column)
            elif rule.kind is not RuleKind.DROP:  # an archive that holds one anyway is ignored
                self.handlers[column.name] = self._handler(column, entry)
        forced = {**dict(entry.status_override), **EXTRA_OVERRIDES.get(table.name, {})}
        self.forced = {n: v for n, v in forced.items() if n in table.columns}

    # -- column handlers ---------------------------------------------------------------

    def _handler(self, column: Column[Any], entry: TableEntry) -> Handler:
        ctx = self.ctx
        rule = entry.rule_for(column.name)
        parents = {fk.column.table.name for fk in column.foreign_keys}
        if "organizations" in parents or rule.kind is RuleKind.TARGET_ORG:
            return lambda value, row, out: ctx.new_org
        if rule.kind is RuleKind.REMAP_USER or "users" in parents:
            return self._user_handler(column)
        if rule.kind is RuleKind.OBJECT_REF:
            return self._object_handler(column)
        if rule.kind is RuleKind.JSON_REFS:
            refs = rule.json_refs
            return lambda value, row, out: self._json(value, refs)
        if column.primary_key or parents & ctx.remapped_tables:
            return lambda value, row, out: ctx.ids.row_id(value)
        return lambda value, row, out: value

    def _user_handler(self, column: Column[Any]) -> Handler:
        def handle(value: Any, row: dict[str, Any], out: Transformed) -> Any:
            if value is None:
                return None
            mapped = self.ctx.ids.user_id(value)
            if mapped is not None:
                return mapped
            out.unmapped_users += 1
            return None if column.nullable else self.ctx.fallback_user

        return handle

    def _object_handler(self, column: Column[Any]) -> Handler:
        ctx = self.ctx
        if column.name == "storage_bucket":
            return lambda value, row, out: ctx.bucket
        pk_key = self.table.columns[self.pk[0]].key
        return lambda value, row, out: keys.document_key(
            str(value), ctx.new_org, str(row.get(pk_key))
        )

    def _json(self, value: Any, refs: Any) -> Any:
        for ref in refs:
            value = self.ctx.ids.json_value(value, ref.path, ref.target_table)
        return value

    # -- rows --------------------------------------------------------------------------

    def transform(self, raw_rows: list[dict[str, Any]]) -> Transformed:
        out = Transformed()
        for raw in raw_rows:
            if self.filter is not None and not self.filter(raw, self.ctx):
                out.skipped += 1
                continue
            row = self._row(raw, out)
            out.rows.append(row)
        return out

    def _row(self, raw: dict[str, Any], out: Transformed) -> dict[str, Any]:
        row: dict[str, Any] = {}
        deferred: list[tuple[str, Any]] = []
        for name, handler in self.handlers.items():
            if name not in raw:
                continue
            key = self.table.columns[name].key
            value = handler(raw[name], row, out)
            if name in self.deferred:
                if value is not None:
                    deferred.append((key, value))
                value = None
            row[key] = value
        pk = row.get(self.table.columns[self.pk[0]].key)
        out.patches.extend(Patch(self.table.name, pk, key, value) for key, value in deferred)
        for column in self.reissued:
            row[column.key] = fresh_value(self.table.name, column)
        for name, value in self.forced.items():
            row[self.table.columns[name].key] = value
        if self.hook is not None:
            self.hook(row, self.ctx, out)
        return row
