"""Identity mapping of an import (R17-08).

Members of the archive are matched to users that already exist on the target by normalized
email; the others are created without a password and without MFA (D13), with a fresh external
auth id. A mapping file can remap a member to another address or drop the member; every row
of a dropped member is reassigned to a named member that stays (never left dangling).
Matched users keep their own profile: their ``users`` rows are never written, and the only
thing they gain is membership of the imported organization, listed in the result.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from app.domains.portability.services.apply import keys
from app.domains.portability.services.apply.ids import parse_uuid
from app.domains.portability.services.apply.options import MemberMapping
from app.domains.portability.services.import_.sinks import normalize_email

MAX_REPORTED_MEMBERS = 500
Lookup = Callable[[list[str]], Awaitable[dict[str, UUID]]]
IdLookup = Callable[[list[UUID]], Awaitable[set[UUID]]]


class IdentityError(Exception):
    """The member mapping cannot be applied; ``code`` is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True)
class MemberResult:
    email: str
    status: str  # matched | created | dropped
    role: str | None = None


@dataclass(slots=True)
class IdentityResult:
    user_map: dict[UUID, UUID] = field(default_factory=dict)
    create_rows: list[dict[str, Any]] = field(default_factory=list)
    created_ids: list[UUID] = field(default_factory=list)
    matched: int = 0
    dropped: int = 0
    member_targets: set[UUID] = field(default_factory=set)
    members: list[MemberResult] = field(default_factory=list)
    members_truncated: bool = False
    fallback_user: UUID | None = None
    dropped_users: set[UUID] = field(default_factory=set)

    def summary(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "created": len(self.created_ids),
            "dropped": self.dropped,
            "members": [vars_of(m) for m in self.members],
            "members_truncated": self.members_truncated,
        }


def vars_of(member: MemberResult) -> dict[str, Any]:
    return {"email": member.email, "status": member.status, "role": member.role}


def _roles(members: Iterable[dict[str, Any]]) -> dict[UUID, str | None]:
    roles: dict[UUID, str | None] = {}
    for row in members:
        user = parse_uuid(row.get("user_id"))
        if user is not None:
            roles.setdefault(user, row.get("role"))
    return roles


def _pick_reassign(
    mapping: MemberMapping, kept: dict[UUID, str], roles: dict[UUID, str | None]
) -> UUID:
    if mapping.reassign_to is not None:
        for old, target in kept.items():
            if mapping.reassign_to == target:
                return old
        raise IdentityError(
            "reassign_target_invalid", "The reassignment target is not a member of the import."
        )
    ordered = sorted(kept, key=lambda old: kept[old])
    owners = [old for old in ordered if roles.get(old) == "owner"]
    return (owners or ordered)[0]


def _rows_by_email(users: Sequence[dict[str, Any]]) -> dict[UUID, dict[str, Any]]:
    result: dict[UUID, dict[str, Any]] = {}
    for row in users:
        old = parse_uuid(row.get("id"))
        if old is not None and isinstance(row.get("email"), str):
            result[old] = row
    return result


def _new_user_row(
    row: dict[str, Any], new_id: UUID, email: str, new_org: UUID, stored: set[UUID], old: UUID
) -> dict[str, Any]:
    avatar = keys.avatar_key(row.get("avatar_url"), new_id) if old in stored else None
    return {
        "id": new_id,
        "organization_id": new_org,
        "email": email,
        "display_name": row.get("display_name"),
        "is_active": row.get("is_active", True),
        "preferences_json": row.get("preferences_json"),
        "avatar_url": avatar,
        "password_state": "unset",
        "hashed_password": None,
        "provisioned_by": "manual",
        **{k: row[k] for k in ("created_at", "updated_at") if row.get(k) is not None},
    }


async def plan_identity(
    users: Sequence[dict[str, Any]],
    members: Sequence[dict[str, Any]],
    mapping: MemberMapping,
    *,
    new_org: UUID,
    lookup: Lookup,
    id_lookup: IdLookup,
    stored_avatars: set[UUID],
) -> IdentityResult:
    rows = _rows_by_email(users)
    roles = _roles(members)
    kept: dict[UUID, str] = {}
    dropped: list[UUID] = []
    for old in sorted(rows, key=lambda u: normalize_email(rows[u]["email"])):
        email = normalize_email(rows[old]["email"])
        target = mapping.members.get(email, email)
        if target is None:
            dropped.append(old)
        else:
            kept[old] = target
    if not kept:
        raise IdentityError("no_members", "The import would have no member left.")
    result = IdentityResult()
    existing = await lookup(sorted(set(kept.values())))
    taken = await id_lookup(list(kept))
    created: dict[str, UUID] = {}
    for old, email in kept.items():
        if email in existing:
            result.user_map[old] = existing[email]
            result.matched += 1
            status = "matched"
        elif email in created:
            result.user_map[old] = created[email]
            status = "created"
        else:
            new_id = uuid5(new_org, str(old)) if old in taken else old
            created[email] = new_id
            result.user_map[old] = new_id
            result.created_ids.append(new_id)
            result.create_rows.append(
                _new_user_row(rows[old], new_id, email, new_org, stored_avatars, old)
            )
            status = "created"
        result.member_targets.add(result.user_map[old])
        result.members.append(MemberResult(email, status, roles.get(old)))
    if dropped:
        fallback = result.user_map[_pick_reassign(mapping, kept, roles)]
        result.fallback_user = fallback
        for old in dropped:
            result.user_map[old] = fallback
            result.members.append(MemberResult(normalize_email(rows[old]["email"]), "dropped"))
        result.dropped = len(dropped)
        result.dropped_users = set(dropped)
    else:
        result.fallback_user = result.user_map[_pick_reassign(MemberMapping(), kept, roles)]
    result.members_truncated = len(result.members) > MAX_REPORTED_MEMBERS
    result.members = result.members[:MAX_REPORTED_MEMBERS]
    return result


def identity_to_json(result: IdentityResult) -> dict[str, Any]:
    """The part of an identity result a resumed run needs (no archive content, no passwords)."""
    return {
        "user_map": {str(k): str(v) for k, v in result.user_map.items()},
        "created": [str(u) for u in result.created_ids],
        "members_of": sorted(str(u) for u in result.member_targets),
        "fallback": str(result.fallback_user) if result.fallback_user else None,
        "matched": result.matched,
        "dropped": result.dropped,
        "dropped_users": sorted(str(u) for u in result.dropped_users),
        "members": [vars_of(m) for m in result.members],
        "members_truncated": result.members_truncated,
        "create_rows": [_row_to_json(r) for r in result.create_rows],
    }


def _row_to_json(row: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v.isoformat() if isinstance(v, datetime) else str(v) if isinstance(v, UUID) else v
        for k, v in row.items()
    }


def _row_from_json(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("id", "organization_id"):
        out[key] = UUID(out[key])
    for key in ("created_at", "updated_at"):
        if out.get(key) is not None:
            out[key] = datetime.fromisoformat(out[key])
    return out


def identity_from_json(data: dict[str, Any]) -> IdentityResult:
    result = IdentityResult()
    result.user_map = {UUID(k): UUID(v) for k, v in dict(data["user_map"]).items()}
    result.created_ids = [UUID(u) for u in data["created"]]
    result.member_targets = {UUID(u) for u in data["members_of"]}
    result.fallback_user = UUID(data["fallback"]) if data.get("fallback") else None
    result.matched = int(data["matched"])
    result.dropped = int(data["dropped"])
    result.dropped_users = {UUID(u) for u in data["dropped_users"]}
    result.members = [MemberResult(**m) for m in data["members"]]
    result.members_truncated = bool(data["members_truncated"])
    result.create_rows = [_row_from_json(r) for r in data["create_rows"]]
    return result
