"""Coverage round 2 for small auth modules and the policy engine edge rules."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.auth import authorization_service as authz
from app.auth import factory as auth_factory
from app.auth import identity_authority, mfa_policy_check, step_up
from app.auth import resource_context_builder as rcb
from app.auth.authorization_service import AuthorizationService
from app.auth.credential_scopes import require_roles_or_scopes
from app.auth.models import AuthenticatedPrincipal
from app.auth.permission_service import PermissionService
from app.auth.policy_engine import (
    _RESOURCE_ACTION_PERMISSIONS,
    Action,
    DenyReason,
    PermissionResult,
    PolicyEngine,
    ResourceContext,
    ResourceType,
    SubjectContext,
)
from app.auth.principal_snapshot import SessionSnapshot
from app.auth.providers.jwt_jwks_provider import JwtJwksAuthProvider
from app.auth.source_authorization_adapter import (
    SourceAuthorizationAdapter,
    SourceAuthorizationAdapterRegistry,
)
from app.core.config import AuthProvider, settings
from app.models.permissions import ROLE_PERMISSIONS, PermissionType

ORG = str(uuid4())
USER = str(uuid4())


def _principal(**kwargs: Any) -> AuthenticatedPrincipal:
    data: dict[str, Any] = {
        "user_id": USER,
        "organization_id": ORG,
        "roles": ["member"],
        "auth_provider": "app",
    }
    data.update(kwargs)
    return AuthenticatedPrincipal(**data)


# ---- permission service ---------------------------------------------------------------------


def test_builtin_permissions_union_known_roles_only() -> None:
    service = PermissionService()
    assert service.get_builtin_permissions([]) == frozenset()
    assert service.get_builtin_permissions(["no-such-role"]) == frozenset()
    combined = service.get_builtin_permissions(["viewer", "member", "no-such-role"])
    assert combined == ROLE_PERMISSIONS["viewer"] | ROLE_PERMISSIONS["member"]


# ---- step up --------------------------------------------------------------------------------


def test_step_up_uuid_helpers() -> None:
    assert step_up._organization_uuid(_principal()) is not None
    assert step_up._organization_uuid(_principal(organization_id=None)) is None
    assert step_up._organization_uuid(_principal(organization_id="nope")) is None
    session_id = str(uuid4())
    assert str(step_up._session_uuid(_principal(auth_session_id=session_id))) == session_id
    assert step_up._session_uuid(_principal()) is None
    assert step_up._session_uuid(_principal(auth_session_id="nope")) is None


# ---- mfa policy -----------------------------------------------------------------------------


async def test_enforce_org_mfa_policy_ignores_malformed_organization_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_mfa_enabled", True)
    request = Request({"type": "http", "headers": [], "path": "/api/v1/documents"})
    session = SessionSnapshot(present=True)

    async def _must_not_load(*_: Any) -> None:
        raise AssertionError("the policy must not be loaded for a malformed organisation id")

    monkeypatch.setattr(mfa_policy_check, "load_policy", _must_not_load)
    await mfa_policy_check.enforce_org_mfa_policy(
        object(),  # type: ignore[arg-type]
        request=request,
        session=session,
        organization_id="not-a-uuid",
        user_id=uuid4(),
    )


# ---- credential scopes, factory, identity authority -----------------------------------------


def test_require_roles_or_scopes_needs_a_permission() -> None:
    with pytest.raises(ValueError, match="at least one permission"):
        require_roles_or_scopes(["admin"], [" ", ""])


def test_auth_provider_factory_fallback_for_pluggable_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_factory.get_auth_provider.cache_clear()
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.internal_jwt)
    try:
        assert isinstance(auth_factory.get_auth_provider(), JwtJwksAuthProvider)
    finally:
        auth_factory.get_auth_provider.cache_clear()


async def test_identity_authority_allows_requests_without_a_foreign_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Request({"type": "http", "headers": [], "path": "/api/v1/auth/mfa"})
    monkeypatch.setattr(settings, "sso_restrict_foreign_identity_sessions", True)
    await identity_authority.require_identity_authority(request, _principal())
    monkeypatch.setattr(settings, "sso_restrict_foreign_identity_sessions", False)
    await identity_authority.require_identity_authority(request, _principal())


async def test_identity_authority_refuses_foreign_identity_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = Request({"type": "http", "headers": [], "path": "/api/v1/auth/mfa"})
    monkeypatch.setattr(settings, "sso_restrict_foreign_identity_sessions", True)
    snapshot = SimpleNamespace()
    refusals: list[Any] = []
    monkeypatch.setattr(identity_authority, "request_snapshot", lambda *_a, **_k: snapshot)
    monkeypatch.setattr(identity_authority, "is_foreign_identity_session", lambda s: True)
    monkeypatch.setattr(
        identity_authority, "refuse", lambda surface, snap, **fields: refusals.append(surface)
    )
    with pytest.raises(HTTPException) as exc:
        await identity_authority.require_identity_authority(request, _principal())
    assert exc.value.status_code == 403
    assert cast(dict[str, Any], exc.value.detail)["code"] == identity_authority.SSO_SESSION_SCOPE
    assert refusals == ["identity"]


# ---- source authorization adapter -----------------------------------------------------------


async def test_source_adapter_registry_and_default_deny() -> None:
    class _Adapter(SourceAuthorizationAdapter):
        source_type = "my_source"

        async def build_resource_context(self, db_session: Any, **kwargs: Any) -> ResourceContext:
            return self.default_deny_context(
                resource_id=kwargs["resource_id"], organization_id=kwargs["organization_id"]
            )

    registry = SourceAuthorizationAdapterRegistry()
    assert registry.registered_types() == []
    adapter = _Adapter()
    registry.register(adapter)
    assert registry.registered_types() == ["my_source"]
    assert registry.get("my_source") is adapter
    assert registry.get("other") is None
    assert registry.get_or_default_deny("my_source") is adapter
    fallback = registry.get_or_default_deny("other")
    assert fallback.source_type == "other"
    context = await fallback.build_resource_context(
        object(),  # type: ignore[arg-type]
        resource_id="r1",
        organization_id=ORG,
        subject_accessible_collection_ids=[],
    )
    assert context.resource_type is ResourceType.unknown
    assert context.resource_id == "r1"


# ---- authorization service ------------------------------------------------------------------


async def test_record_deny_skips_without_organization_and_explains_decisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AuthorizationService()

    def _no_session() -> None:
        raise AssertionError("no audit session may be opened without an organisation")

    monkeypatch.setattr(authz, "SessionLocal", _no_session)
    resource = ResourceContext(resource_type=ResourceType.document, resource_id="d1")
    subject = SubjectContext(
        user_id=USER,
        organization_id=ORG,
        roles=frozenset({"viewer"}),
        resolved_permissions=ROLE_PERMISSIONS["viewer"],
    )
    result = PolicyEngine().authorize(subject, Action.delete, resource)
    assert result.result is PermissionResult.deny
    await service._record_deny(_principal(organization_id=None), Action.delete, resource, result)

    text = service.explain_decision(result)
    assert text.startswith("Authorization: DENY")
    assert f"subject    : {USER}" in text


# ---- policy engine --------------------------------------------------------------------------


def test_resource_context_uses_first_owner_id_as_owner() -> None:
    context = ResourceContext(
        resource_type=ResourceType.document, organization_id=ORG, owner_ids=[USER]
    )
    assert context.owner_user_id == USER
    explicit = ResourceContext(
        resource_type=ResourceType.document,
        organization_id=ORG,
        owner_user_id="explicit",
        owner_ids=[USER],
    )
    assert explicit.owner_user_id == "explicit"


def test_uploader_delete_falls_back_to_role_permissions() -> None:
    engine = PolicyEngine()
    resource = ResourceContext(
        resource_type=ResourceType.document, organization_id=ORG, owner_user_id=USER
    )
    # no pre-resolved permissions: the engine derives them from the role names
    allowed = SubjectContext(
        user_id=USER,
        organization_id=ORG,
        roles=frozenset({"member"}),
        resolved_permissions=frozenset(),
    )
    result = engine.authorize(allowed, Action.delete, resource)
    assert PermissionType.documents_upload in ROLE_PERMISSIONS["member"]
    assert result.result is PermissionResult.allow
    assert result.matched_rule == "document_owner_delete"

    # a role without upload permission cannot use the uploader fallback
    viewer = SubjectContext(
        user_id=USER,
        organization_id=ORG,
        roles=frozenset({"viewer"}),
        resolved_permissions=frozenset(),
    )
    denied = engine.authorize(viewer, Action.delete, resource)
    assert denied.result is PermissionResult.deny
    assert denied.deny_reason is DenyReason.insufficient_role


def test_unmapped_resource_action_pairs_default_to_deny() -> None:
    unmapped = next(
        (rtype, action)
        for rtype in ResourceType
        for action in Action
        if rtype is not ResourceType.unknown and (rtype, action) not in _RESOURCE_ACTION_PERMISSIONS
    )
    subject = SubjectContext(
        user_id=USER,
        organization_id=ORG,
        roles=frozenset({"member"}),
        resolved_permissions=ROLE_PERMISSIONS["member"],
    )
    resource = ResourceContext(resource_type=unmapped[0], organization_id=ORG, resource_id="x")
    result = PolicyEngine().authorize(subject, unmapped[1], resource)
    assert result.result is PermissionResult.deny
    assert result.deny_reason is DenyReason.insufficient_role
    assert result.matched_rule == "default"
    assert "role_permission:pass(no_mapping)" in result.trace


# ---- resource context builder ---------------------------------------------------------------


class _Db:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.queries = 0

    async def execute(self, statement: Any) -> list[tuple[Any, ...]]:
        self.queries += 1
        return self.rows


async def test_batch_builders_short_circuit_on_empty_input() -> None:
    db = _Db([])
    org = uuid4()
    assert await rcb.batch_get_collection_ids_for_documents(db, document_ids=[]) == {}  # type: ignore[arg-type]
    for fn in (rcb.batch_get_explicit_grants, rcb.batch_get_explicit_denies):
        assert (
            await fn(
                db,  # type: ignore[arg-type]
                organization_id=org,
                resource_type=ResourceType.document,
                resource_ids=[],
            )
            == {}
        )
    assert (
        await rcb.batch_get_connector_acl_user_ids(db, organization_id=org, connection_ids=[])  # type: ignore[arg-type]
        == {}
    )
    assert (
        await rcb.batch_get_connection_ids_for_external_items(db, external_item_ids=[])  # type: ignore[arg-type]
        == {}
    )
    assert db.queries == 0


async def test_batch_builders_group_rows_and_skip_incomplete_ones() -> None:
    org, user_a, user_b, conn = uuid4(), uuid4(), uuid4(), uuid4()
    rows = [("res-1", user_a), ("res-1", user_b), ("res-2", None), (None, user_a)]
    for fn in (rcb.batch_get_explicit_grants, rcb.batch_get_explicit_denies):
        grouped = await fn(
            _Db(rows),  # type: ignore[arg-type]
            organization_id=org,
            resource_type=ResourceType.document,
            resource_ids=["res-1", "res-2"],
        )
        assert grouped == {"res-1": [str(user_a), str(user_b)]}

    acl = await rcb.batch_get_connector_acl_user_ids(
        _Db([(conn, user_a), (conn, user_b), (conn, None), (None, user_a)]),  # type: ignore[arg-type]
        organization_id=org,
        connection_ids=[conn],
    )
    assert acl == {str(conn): [str(user_a), str(user_b)]}
