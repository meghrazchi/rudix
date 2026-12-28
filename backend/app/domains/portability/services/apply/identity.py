"""Identity mapping of an import (R17-08).

Members of the archive are matched to users that already exist on the target by normalized
email; the others are created without a password and without MFA (D13), with a fresh external
auth id. A mapping file can remap a member to another address or drop the member; every row
of a dropped member is reassigned to a named member that stays (never left dangling).
Matched users keep their own profile: their ``users`` rows are never written, and the only
thing they gain is membership of the imported organization, listed in the result.

Who may be matched depends on the audience (R17-08 review). The operator CLI is trusted and
matches every address. The owner API enrols an existing user only when the mapping file lists the
address under ``allow_existing``; the others are skipped (their rows go to the acting user) and
only counted, as the follow-up ``invite_existing_users``. A matched user never becomes owner
through the API, the acting user becomes the owner, and an import that would leave the new
organization without an owner is refused.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid5

from app.domains.portability.services.apply import keys
from app.domains.portability.services.apply.ids import parse_uuid
from app.domains.portability.services.apply.options import MemberMapping
from app.domains.portability.services.import_.sinks import normalize_email

MAX_REPORTED_MEMBERS = 500
OWNER = "owner"
CAPPED_ROLE = "admin"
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
    status: str  # matched | created | dropped (skipped existing users are only counted)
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
    skipped_existing: int = 0
    role_overrides: dict[UUID, str] = field(default_factory=dict)
    synthetic_members: list[UUID] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "matched": self.matched,
            "created": len(self.created_ids),
            "dropped": self.dropped,
            "skipped_existing": self.skipped_existing,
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


def _split(
    rows: dict[UUID, dict[str, Any]], mapping: MemberMapping
) -> tuple[dict[UUID, str], list[UUID]]:
    kept: dict[UUID, str] = {}
    dropped: list[UUID] = []
    for old in sorted(rows, key=lambda u: normalize_email(rows[u]["email"])):
        email = normalize_email(rows[old]["email"])
        target = mapping.members.get(email, email)
        if target is None:
            dropped.append(old)
        else:
            kept[old] = target
    return kept, dropped


async def plan_identity(
    users: Sequence[dict[str, Any]],
    members: Sequence[dict[str, Any]],
    mapping: MemberMapping,
    *,
    new_org: UUID,
    lookup: Lookup,
    id_lookup: IdLookup,
    stored_avatars: set[UUID],
    audience: str = "owner",
    acting_user: UUID | None = None,
    owner_email: str | None = None,
) -> IdentityResult:
    by_owner = audience != "operator"
    if by_owner and acting_user is None:
        raise IdentityError("no_owner", "The import has no acting user to own the organization.")
    rows = _rows_by_email(users)
    roles = _roles(members)
    kept, dropped = _split(rows, mapping)
    result = IdentityResult()
    existing = await lookup(sorted(set(kept.values())))
    skipped: list[UUID] = []
    if by_owner:
        allowed = set(mapping.allow_existing)
        skipped = [o for o, e in kept.items() if e in existing and e not in allowed]
        for old in skipped:
            del kept[old]
        result.skipped_existing = len(skipped)
    if not kept and not by_owner:
        raise IdentityError("no_members", "The import would have no member left.")
    taken = await id_lookup(list(kept))
    created: dict[str, UUID] = {}
    for old, email in kept.items():
        if email in existing:
            result.user_map[old] = existing[email]
            result.matched += 1
            status = "matched"
            if by_owner and roles.get(old) == OWNER:
                result.role_overrides[existing[email]] = CAPPED_ROLE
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
    if by_owner:
        _add_owner(result, cast(UUID, acting_user))
    else:
        await _operator_owner(result, kept, roles, owner_email, lookup)
    fallback = _fallback(mapping, kept, roles, result, acting_user if by_owner else None)
    result.fallback_user = fallback
    for old in dropped:
        result.members.append(MemberResult(normalize_email(rows[old]["email"]), "dropped"))
    for old in [*dropped, *skipped]:
        result.user_map[old] = fallback
    result.dropped = len(dropped)
    result.dropped_users = {*dropped, *skipped}
    result.members_truncated = len(result.members) > MAX_REPORTED_MEMBERS
    result.members = result.members[:MAX_REPORTED_MEMBERS]
    return result


def _add_owner(result: IdentityResult, user: UUID) -> None:
    """The acting user owns the new organization (a member row is added when none exists)."""
    result.role_overrides[user] = OWNER
    if user not in result.member_targets:
        result.synthetic_members.append(user)
        result.member_targets.add(user)


async def _operator_owner(
    result: IdentityResult,
    kept: dict[UUID, str],
    roles: dict[UUID, str | None],
    owner_email: str | None,
    lookup: Lookup,
) -> None:
    """The CLI keeps an owner of the archive, or names one with ``--owner``."""
    if owner_email is None:
        if not any(roles.get(old) == OWNER for old in kept):
            raise IdentityError(
                "no_owner", "The import would leave the organization without owner."
            )
        return
    for old, email in kept.items():
        if email == owner_email:
            result.role_overrides[result.user_map[old]] = OWNER
            return
    found = (await lookup([owner_email])).get(owner_email)
    if found is None:
        raise IdentityError("owner_invalid", "The named owner is not a member or a known user.")
    _add_owner(result, found)


def _fallback(
    mapping: MemberMapping,
    kept: dict[UUID, str],
    roles: dict[UUID, str | None],
    result: IdentityResult,
    acting_user: UUID | None,
) -> UUID:
    """Who receives the rows of members that are not imported."""
    if mapping.reassign_to is not None or acting_user is None:
        return result.user_map[_pick_reassign(mapping, kept, roles)]
    return acting_user


def identity_to_json(result: IdentityResult) -> dict[str, Any]:
    """The part of an identity result a resumed run needs (no archive content, no passwords)."""
    return {
        "user_map": {str(k): str(v) for k, v in result.user_map.items()},
        "created": [str(u) for u in result.created_ids],
        "members_of": sorted(str(u) for u in result.member_targets),
        "fallback": str(result.fallback_user) if result.fallback_user else None,
        "matched": result.matched,
        "dropped": result.dropped,
        "skipped_existing": result.skipped_existing,
        "roles": {str(k): v for k, v in result.role_overrides.items()},
        "synthetic": [str(u) for u in result.synthetic_members],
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
    result.skipped_existing = int(data.get("skipped_existing", 0))
    result.role_overrides = {UUID(k): str(v) for k, v in dict(data.get("roles") or {}).items()}
    result.synthetic_members = [UUID(u) for u in data.get("synthetic") or []]
    result.dropped_users = {UUID(u) for u in data["dropped_users"]}
    result.members = [MemberResult(**m) for m in data["members"]]
    result.members_truncated = bool(data["members_truncated"])
    result.create_rows = [_row_from_json(r) for r in data["create_rows"]]
    return result
