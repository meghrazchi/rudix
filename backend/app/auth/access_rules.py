"""Access rules that an administrator saved: the one place that reads and interprets them.

A rule allows or blocks one action for a person or a role, on one resource or on all resources
of a type. Lists, single documents, chat, agent tools and the access checker all get their
rules here, so they cannot disagree. The policy engine decides what a matching rule means.

Allow rules open exactly their action. Block rules also close what depends on the action:
without reading there is no searching, citing or changing.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.policy_engine import AccessRule, Action, ResourceType, RuleEffect
from app.models.authorization import ResourceAccessDeny, ResourceAccessGrant
from app.models.collection import Collection as CollectionRow
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

FULL_ACCESS_ROLES = frozenset({OrganizationRole.owner.value, OrganizationRole.admin.value})
RULE_ROLES = frozenset(role.value for role in OrganizationRole)

_ALLOWS: dict[str, frozenset[Action]] = {
    "read_only": frozenset({Action.list, Action.view}),
    # Finding a document is not yet quoting it: answers also need ``cite``.
    "search": frozenset({Action.search, Action.chat}),
    # A document can only be quoted in an answer when the chat may find it.
    "cite": frozenset({Action.cite, Action.search, Action.chat}),
    "export": frozenset({Action.export}),
    "manage": frozenset({Action.manage}),
}
_BLOCKS: dict[str, frozenset[Action]] = {
    "read_only": frozenset(Action),
    "search": frozenset({Action.search, Action.chat, Action.cite}),
    "cite": frozenset({Action.cite}),
    "export": frozenset({Action.export}),
    "manage": frozenset({Action.manage, Action.delete}),
}

# What is checked somewhere. Everything else is refused when a rule is saved, and reported
# as "not applied" for rules saved earlier. Rules of a collection and block rules of a
# connected source also cover their documents.
_READING = frozenset({"read_only", "search", "cite", "export"})
_SUPPORTED: dict[RuleEffect, dict[str, frozenset[str]]] = {
    RuleEffect.allow: {
        ResourceType.document.value: _READING | {"manage"},
        ResourceType.collection.value: _READING,
    },
    RuleEffect.deny: {
        ResourceType.document.value: _READING | {"manage"},
        ResourceType.collection.value: _READING,
        ResourceType.connector.value: frozenset({"read_only"}),
    },
}

# An allow rule never opens a document that is being removed or that a check holds back.
_CLOSED_STATUSES = frozenset(
    {
        DocumentStatus.quarantined.value,
        DocumentStatus.blocked.value,
        DocumentStatus.infected.value,
        DocumentStatus.pending_scan.value,
        DocumentStatus.delete_requested.value,
        DocumentStatus.deleting.value,
        DocumentStatus.deleted.value,
    }
)


def supported_actions(effect: RuleEffect, resource_type: str) -> frozenset[str]:
    """The stored actions a rule of this kind can name for the resource type."""
    return _SUPPORTED[effect].get(resource_type, frozenset())


def blocked_actions(action: str) -> frozenset[Action]:
    return _BLOCKS.get(action, frozenset())


def allowed_actions(action: str) -> frozenset[Action]:
    return _ALLOWS.get(action, frozenset())


def not_expired(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return True
    aware = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
    return aware > now


def normal_id(value: str) -> str:
    """The spelling ``str(uuid)`` gives; other identifiers are only trimmed."""
    try:
        return str(UUID(value.strip()))
    except ValueError:
        return value.strip()


# ── Who a rule names ──────────────────────────────────────────────────────────


def _stored_person(row: Any) -> str | None:
    """The person's id when the row holds one (rules saved earlier have only the value)."""
    if row.user_id is not None:
        return str(row.user_id)
    try:
        return str(UUID(row.principal_value.strip()))
    except ValueError:
        return None


def rule_role(row: Any) -> str | None:
    if row.principal_type != "role":
        return None
    return str(row.role_name or row.principal_value).strip().lower()


async def rule_person_ids(session: AsyncSession, rows: Iterable[Any]) -> dict[UUID, str]:
    """``{rule id: user id}`` for the rules that name a person, by id or by email address."""
    people: dict[UUID, str] = {}
    by_email: dict[str, list[UUID]] = {}
    for row in rows:
        if row.principal_type != "user":
            continue
        person = _stored_person(row)
        if person is not None:
            people[row.id] = person
        elif "@" in row.principal_value:
            by_email.setdefault(row.principal_value.strip().lower(), []).append(row.id)
    if by_email:
        users = await session.execute(
            select(User.id, func.lower(User.email)).where(func.lower(User.email).in_(by_email))
        )
        for user_id, email in users:
            people.update(dict.fromkeys(by_email[email], str(user_id)))
    return people


async def member_role(session: AsyncSession, *, organization_id: UUID, user_id: UUID) -> str | None:
    role: str | None = await session.scalar(
        select(OrganizationMember.role).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    return role


# ── Loading ───────────────────────────────────────────────────────────────────


@dataclass
class RuleIndex:
    """The rules in force of one organization, by resource type and id."""

    _rules: dict[tuple[str, str | None], list[AccessRule]] = field(default_factory=dict)

    def add(self, resource_type: str, resource_id: str | None, rule: AccessRule) -> None:
        self._rules.setdefault((resource_type, resource_id), []).append(rule)

    def of(self, resource_type: ResourceType, resource_id: str | None) -> tuple[AccessRule, ...]:
        """Rules for this resource and for its whole type."""
        found = list(self._rules.get((resource_type.value, None), ()))
        if resource_id is not None:
            found += self._rules.get((resource_type.value, normal_id(resource_id)), ())
        return tuple(found)

    def ids(self, resource_type: ResourceType) -> set[str]:
        return {
            resource_id
            for kind, resource_id in self._rules
            if kind == resource_type.value and resource_id is not None
        }


async def load_rules(
    session: AsyncSession,
    *,
    organization_id: UUID,
    resource_ids: Mapping[ResourceType, Collection[str] | None],
) -> RuleIndex:
    """The active rules of the given types: whole-type rules plus those of ``resource_ids``.

    ``None`` instead of ids loads all rules of a type. One query, and a second one only when a
    rule saved earlier names a person by email address.
    """
    now = datetime.now(tz=UTC)

    def of_table(model: Any, effect: RuleEffect) -> Any:
        wanted = [
            and_(
                model.resource_type == kind.value,
                or_(
                    model.resource_id.is_(None),
                    func.lower(func.trim(model.resource_id)).in_({i.lower() for i in ids}),
                )
                if ids is not None
                else literal(True),
            )
            for kind, ids in resource_ids.items()
        ]
        return select(
            literal(effect.value).label("effect"),
            model.id,
            model.principal_type,
            model.principal_value,
            model.user_id,
            model.role_name,
            model.resource_type,
            model.resource_id,
            model.action,
        ).where(
            model.organization_id == organization_id,
            model.status == "active",
            model.principal_type.in_(("user", "role")),
            or_(model.expires_at.is_(None), model.expires_at > now),
            or_(*wanted),
        )

    statement = union_all(
        of_table(ResourceAccessGrant, RuleEffect.allow),
        of_table(ResourceAccessDeny, RuleEffect.deny),
    )
    rows = list(await session.execute(statement))
    people = await rule_person_ids(session, rows)
    index = RuleIndex()
    for row in rows:
        effect = RuleEffect(row.effect)
        person, role = people.get(row.id), rule_role(row)
        if row.action not in supported_actions(effect, row.resource_type):
            continue
        if person is None and role is None:
            continue
        actions = _ALLOWS if effect is RuleEffect.allow else _BLOCKS
        index.add(
            row.resource_type,
            normal_id(row.resource_id) if row.resource_id is not None else None,
            AccessRule(effect=effect, actions=actions[row.action], user_id=person, role=role),
        )
    return index


async def _live_collections(
    session: AsyncSession,
    organization_id: UUID,
    index: RuleIndex,
    collection_ids: Mapping[str, Sequence[str]],
) -> set[str]:
    """Collections whose allow rules count: a deleted collection opens nothing."""
    opened = {
        collection_id
        for ids in collection_ids.values()
        for collection_id in ids
        if any(
            rule.effect is RuleEffect.allow
            for rule in index.of(ResourceType.collection, collection_id)
        )
    }
    if not opened:
        return set()
    rows = await session.scalars(
        select(CollectionRow.id).where(
            CollectionRow.id.in_({UUID(i) for i in opened}),
            CollectionRow.organization_id == organization_id,
            CollectionRow.is_archived.is_(False),
        )
    )
    return {str(collection_id) for collection_id in rows}


async def load_document_rules(
    session: AsyncSession,
    *,
    organization_id: UUID,
    documents: Sequence[Any],
    collection_ids: Mapping[str, Sequence[str]],
    connector_ids: Mapping[str, str],
) -> dict[str, tuple[AccessRule, ...]]:
    """``{document id: rules}``, with the rules of its collections and connected source."""
    index = await load_rules(
        session,
        organization_id=organization_id,
        resource_ids={
            ResourceType.document: {str(document.id) for document in documents},
            ResourceType.collection: {i for ids in collection_ids.values() for i in ids},
            ResourceType.connector: set(connector_ids.values()),
        },
    )
    live = await _live_collections(session, organization_id, index, collection_ids)
    result: dict[str, tuple[AccessRule, ...]] = {}
    for document in documents:
        key = str(document.id)
        rules = list(index.of(ResourceType.document, key))
        for collection_id in collection_ids.get(key, ()):
            rules += (
                rule
                for rule in index.of(ResourceType.collection, collection_id)
                if rule.effect is RuleEffect.deny or collection_id in live
            )
        if key in connector_ids:
            rules += index.of(ResourceType.connector, connector_ids[key])
        if getattr(document, "status", None) in _CLOSED_STATUSES:
            rules = [rule for rule in rules if rule.effect is RuleEffect.deny]
        result[key] = tuple(dict.fromkeys(rules))
    return result


# ── Collections (their visibility is decided in SQL) ──────────────────────────


@dataclass(frozen=True)
class CollectionRules:
    """What the reading rules say about collections for one person."""

    allow_all: bool = False
    deny_all: bool = False
    allowed: frozenset[UUID] = frozenset()
    denied: frozenset[UUID] = frozenset()


async def collection_rules_for(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, roles: Collection[str]
) -> CollectionRules:
    index = await load_rules(
        session, organization_id=organization_id, resource_ids={ResourceType.collection: None}
    )
    ids = index.ids(ResourceType.collection)
    whole = index.of(ResourceType.collection, None)
    if not ids and not whole:
        return CollectionRules()
    names = frozenset(roles)
    if not names:
        # API keys carry no role; the rules for the role of the person behind the key count.
        role = await member_role(session, organization_id=organization_id, user_id=user_id)
        names = frozenset({role} if role else ())

    def says(rules: Iterable[AccessRule], effect: RuleEffect) -> bool:
        return any(
            rule.effect is effect and rule.matches(str(user_id), names, Action.view)
            for rule in rules
        )

    def matching(effect: RuleEffect) -> frozenset[UUID]:
        return frozenset(
            UUID(i)
            for i in ids
            if _is_uuid(i) and says(index.of(ResourceType.collection, i), effect)
        )

    return CollectionRules(
        allow_all=says(whole, RuleEffect.allow),
        deny_all=says(whole, RuleEffect.deny),
        allowed=matching(RuleEffect.allow),
        denied=matching(RuleEffect.deny),
    )


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True
