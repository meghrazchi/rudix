"""Saved access rules are applied: people, roles, whole types, actions, expiry (docs/22)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from access_rule_support import (
    add_collection,
    add_document,
    add_member,
    add_org,
    add_rule,
    add_synced_document,
    allowed_actions_of,
    key_principal,
    principal,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.access_check import check_member_access
from app.auth.access_rules import load_rules, normal_id
from app.auth.policy_engine import (
    AccessRule,
    Action,
    PermissionResult,
    PolicyEngine,
    ResourceContext,
    ResourceType,
    RuleEffect,
    SubjectContext,
)
from app.domains.collections.repositories.collections import CollectionRepository
from app.models.organization_member import OrganizationMember
from tests.query_count import count_queries

pytestmark = pytest.mark.asyncio

READ = {"list", "view"}
# What the member role gives for a document outside every collection.
MEMBER = {"list", "view", "search", "chat", "cite", "export", "create"}
SOON = timedelta(hours=1)


@pytest.mark.parametrize(
    ("action", "lost"),
    [
        ("read_only", MEMBER),
        ("search", {"search", "chat", "cite"}),
        ("cite", {"cite"}),
        ("export", {"export"}),
    ],
)
@pytest.mark.parametrize("whole_type", [False, True])
@pytest.mark.parametrize("by", ["person", "role", "email"])
async def test_a_block_rule_takes_away_its_action_and_what_depends_on_it(
    db_session: AsyncSession, action: str, lost: set[str], whole_type: bool, by: str
) -> None:
    org = await add_org(db_session)
    user, other = await add_member(db_session, org), await add_member(db_session, org, "viewer")
    document, second = await add_document(db_session, org), await add_document(db_session, org)
    values = {"principal_value": f" {user.email.upper()} "} if by == "email" else {}
    await add_rule(
        db_session,
        "deny",
        org,
        who=" Member " if by == "role" else user,
        what=None if whole_type else document,
        action=action,
        **values,
    )

    me = principal(org, user)
    assert await allowed_actions_of(db_session, org, me, document) == MEMBER - lost
    expected = MEMBER - lost if whole_type else MEMBER
    assert await allowed_actions_of(db_session, org, me, second) == expected
    viewer = principal(org, other, "viewer")
    assert await allowed_actions_of(db_session, org, viewer, document) == MEMBER - {"create"}


@pytest.mark.parametrize(
    ("action", "gained"),
    [
        ("read_only", READ),
        ("search", {"search", "chat"}),
        ("cite", {"cite", "search", "chat"}),
        ("export", {"export"}),
        ("manage", {"manage"}),
        ("sync", set()),  # nothing checks it for a document
    ],
)
@pytest.mark.parametrize("scope", ["document", "documents", "collection", "collections"])
async def test_an_allow_rule_opens_exactly_its_action(
    db_session: AsyncSession, action: str, gained: set[str], scope: str
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    collection = await add_collection(db_session, org, document)
    me = principal(org, user)
    assert await allowed_actions_of(db_session, org, me, document) == set()

    whole = scope.endswith("s")
    kind = scope.removesuffix("s")
    target = None if whole else (document if kind == "document" else collection)
    await add_rule(db_session, "allow", org, who=user, what=target, of=kind, action=action)

    if kind == "collection" and action == "manage":
        gained = set()
    assert await allowed_actions_of(db_session, org, me, document) == gained


async def test_a_block_wins_over_an_allow_rule(db_session: AsyncSession) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    await add_collection(db_session, org, document)
    await add_rule(db_session, "allow", org, who=user, what=document)
    await add_rule(db_session, "allow", org, who=user, what=document, action="export")
    await add_rule(db_session, "deny", org, who="member", action="export")

    assert await allowed_actions_of(db_session, org, principal(org, user), document) == READ


async def test_expired_revoked_and_foreign_rules_do_not_count(db_session: AsyncSession) -> None:
    org, other = await add_org(db_session), await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    now = datetime.now(tz=UTC)
    ended = await add_rule(db_session, "deny", org, who=user, expires_at=now - SOON)
    revoked = await add_rule(db_session, "deny", org, who=user, status="revoked")
    await add_rule(db_session, "deny", other, who=user, what=document)
    await add_rule(db_session, "deny", org, who="x", principal_type="team")
    await add_rule(db_session, "deny", org, who=user, principal_value="Some Name")
    me = principal(org, user)
    assert await allowed_actions_of(db_session, org, me, document) == MEMBER

    ended.expires_at = now + SOON
    await db_session.flush()
    assert await allowed_actions_of(db_session, org, me, document) == set()
    ended.status, revoked.status = "revoked", "active"
    await db_session.flush()
    assert await allowed_actions_of(db_session, org, me, document) == set()
    revoked.status = "revoked"
    await db_session.flush()
    assert await allowed_actions_of(db_session, org, me, document) == MEMBER


@pytest.mark.parametrize("status", ["quarantined", "blocked", "delete_requested", "deleted"])
async def test_an_allow_rule_does_not_open_a_document_held_back(
    db_session: AsyncSession, status: str
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org, status=status)
    await add_collection(db_session, org, document)
    await add_rule(db_session, "allow", org, who=user, what=document)
    assert await allowed_actions_of(db_session, org, principal(org, user), document) == set()


async def test_rules_of_a_deleted_collection_open_nothing(db_session: AsyncSession) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    collection = await add_collection(db_session, org, document, archived=True)
    await add_rule(db_session, "allow", org, who=user, what=collection, of="collection")
    assert await allowed_actions_of(db_session, org, principal(org, user), document) == set()


async def test_the_source_wins_over_an_allow_rule(db_session: AsyncSession) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    _, document = await add_synced_document(db_session, org, policy="enforced")
    await add_rule(db_session, "allow", org, who=user, what=document)
    assert await allowed_actions_of(db_session, org, principal(org, user), document) == set()


async def test_a_block_on_a_connected_source_covers_its_documents(
    db_session: AsyncSession,
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    connection, document = await add_synced_document(db_session, org, policy="record_only")
    uploaded = await add_document(db_session, org)
    me = principal(org, user)
    assert await allowed_actions_of(db_session, org, me, document) == MEMBER
    await add_rule(db_session, "deny", org, who=user, what=connection, of="connector")
    assert await allowed_actions_of(db_session, org, me, document) == set()
    assert await allowed_actions_of(db_session, org, me, uploaded) == MEMBER


async def test_an_api_key_keeps_its_scopes_and_the_rules_of_its_owner(
    db_session: AsyncSession,
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org, "developer")
    opened, closed = await add_document(db_session, org), await add_document(db_session, org)
    await add_collection(db_session, org, opened)
    for action in ("read_only", "manage"):
        await add_rule(db_session, "allow", org, who=user, what=opened, action=action)
    await add_rule(db_session, "deny", org, who="developer", what=closed)

    key = key_principal(org, user, "documents:view", "chat:use_collections")
    assert await allowed_actions_of(db_session, org, key, opened) == READ
    assert await allowed_actions_of(db_session, org, key, closed) == set()
    stranger = key.model_copy(update={"user_id": "service"})
    assert "view" in await allowed_actions_of(db_session, org, stranger, closed)


def _context(**values) -> ResourceContext:
    rule = AccessRule(RuleEffect.allow, frozenset({Action.view}), user_id="u")
    return ResourceContext(
        resource_type=ResourceType.document,
        resource_id="d",
        organization_id="o",
        access_rules=[rule],
        **values,
    )


async def test_an_access_list_of_a_source_limits_an_allow_rule() -> None:
    subject = SubjectContext(
        user_id="u", organization_id="o", roles=frozenset(), resolved_permissions=frozenset({"x"})
    )
    engine = PolicyEngine()
    listed = _context(connector_id="c", connector_allowed_user_ids=["u"])
    hidden = _context(connector_id="c", connector_allowed_user_ids=["other"])
    assert engine.authorize(subject, Action.view, listed).result is PermissionResult.allow
    assert engine.authorize(subject, Action.view, hidden).result is PermissionResult.deny


# ── Collections ───────────────────────────────────────────────────────────────


async def _visible(db: AsyncSession, org, who, *, reading: bool = True) -> set:
    repo = CollectionRepository()
    kwargs = {
        "organization_id": org.id,
        "user_id": UUID(who.user_id),
        "user_roles": who.roles,
        "with_allow_rules": reading,
    }
    found = await repo.list(db, **kwargs)
    assert await repo.count(db, **kwargs) == len(found)
    return {collection.id for collection in found}


async def test_collection_rules_decide_which_collections_are_shown(
    db_session: AsyncSession,
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    private = await add_collection(db_session, org)
    hidden = await add_collection(db_session, org)
    shared = await add_collection(db_session, org, policy="org_wide")
    me = principal(org, user)
    assert await _visible(db_session, org, me) == {shared.id}

    await add_rule(db_session, "allow", org, who="member", what=private, of="collection")
    await add_rule(db_session, "allow", org, who=user, what="not-an-id", of="collection")
    assert await _visible(db_session, org, me) == {shared.id, private.id}
    # Only for reading: whoever changes a collection does not get it from the rule.
    assert await _visible(db_session, org, me, reading=False) == {shared.id}
    # The key of a member follows the rules for members.
    key = key_principal(org, user, "collections:view")
    assert await _visible(db_session, org, key) == {shared.id, private.id}
    stranger = key.model_copy(update={"user_id": str(uuid4())})
    assert await _visible(db_session, org, stranger) == {shared.id}

    everything = await add_rule(db_session, "allow", org, who=user, of="collection")
    assert await _visible(db_session, org, me) == {shared.id, private.id, hidden.id}
    await add_rule(db_session, "deny", org, who=user, what=shared, of="collection")
    assert await _visible(db_session, org, me) == {private.id, hidden.id}
    await add_rule(db_session, "deny", org, who="member", of="collection")
    assert everything.status == "active"
    assert await _visible(db_session, org, me) == set()
    admin = await add_member(db_session, org, "admin")
    assert len(await _visible(db_session, org, principal(org, admin, "admin"))) == 3


async def test_a_blocked_collection_covers_its_documents_everywhere(
    db_session: AsyncSession,
) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    blocked = await add_collection(db_session, org, document, policy="org_wide")
    await add_collection(db_session, org, document, policy="org_wide")
    await add_rule(db_session, "deny", org, who=user, what=blocked, of="collection")
    assert await allowed_actions_of(db_session, org, principal(org, user), document) == set()


# ── The access checker, and the queries behind it ─────────────────────────────


async def _check(db: AsyncSession, org, user, action: Action, kind: ResourceType, what) -> str:
    member = OrganizationMember(organization_id=org.id, user_id=user.id, role="member")
    result = await check_member_access(
        db,
        organization_id=org.id,
        member=member,
        action=action,
        resource_type=kind,
        resource_id=what,
    )
    return f"{result.result.value}:{result.matched_rule}"


async def test_the_access_checker_agrees(db_session: AsyncSession) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    document = await add_document(db_session, org)
    private = await add_collection(db_session, org)
    _, sourced = await add_synced_document(db_session, org, policy="enforced")
    doc, col = ResourceType.document, ResourceType.collection
    args = (db_session, org, user, Action.view)

    assert await _check(*args, doc, str(document.id)) == "allow:role_permission"
    assert await _check(*args, doc, str(sourced.id)) == "deny:source_access"
    assert await _check(*args, col, str(private.id)) == "deny:collection_allow"
    assert await _check(*args, col, str(uuid4())) == "allow:role_permission"
    assert await _check(*args, col, None) == "allow:role_permission"
    await add_rule(db_session, "allow", org, who=user, what=private, of="collection")
    assert await _check(*args, col, str(private.id)) == "allow:explicit_resource_allow"
    await add_rule(db_session, "deny", org, who="member")
    for what in (str(document.id), str(uuid4()), "not-an-id", None):
        assert await _check(*args, doc, what) == "deny:explicit_resource_deny"


async def test_the_number_of_queries_does_not_grow(db_session: AsyncSession) -> None:
    org = await add_org(db_session)
    user = await add_member(db_session, org)
    ids = {str((await add_document(db_session, org)).id) for _ in range(5)}
    for document_id in ids:
        await add_rule(db_session, "deny", org, who=user, what=document_id)
        await add_rule(
            db_session, "allow", org, who=user, what=document_id, principal_value=user.email
        )
    with count_queries(db_session) as counter:
        rules = await load_rules(
            db_session, organization_id=org.id, resource_ids={ResourceType.document: ids}
        )
    assert counter.count == 2
    assert all(len(rules.of(ResourceType.document, i)) == 2 for i in ids)


async def test_the_rule_query_is_valid_for_postgresql() -> None:
    seen: list[str] = []

    class Session:
        async def execute(self, statement):
            seen.append(str(statement.compile(dialect=postgresql.dialect())))
            return []

    index = await load_rules(
        Session(),  # type: ignore[arg-type]
        organization_id=uuid4(),
        resource_ids={ResourceType.document: {"A"}, ResourceType.collection: None},
    )
    assert "UNION ALL" in seen[0] and "lower(trim(" in seen[0]
    assert index.of(ResourceType.document, "a") == ()
    assert normal_id(" x ") == "x"


async def test_the_rule_query_also_runs_on_postgresql() -> None:
    session = SimpleNamespace(execute=AsyncMock(return_value=[]))
    await load_rules(
        session,  # type: ignore[arg-type]
        organization_id=uuid4(),
        resource_ids={ResourceType.document: {str(uuid4())}, ResourceType.collection: None},
    )
    [call] = session.execute.await_args_list
    sql = str(call.args[0].compile(dialect=postgresql.dialect()))
    assert "UNION ALL" in sql and "resource_access_denies.expires_at >" in sql
    for sqlite_only in ("datetime(", "julianday", "json_extract"):
        assert sqlite_only not in sql
