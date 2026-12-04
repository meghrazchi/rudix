"""R11-03: model_credentials permissions are owner-only and never delegable."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.permission_service import PermissionService
from app.domains.api_keys.schemas.api_keys import CreateApiKeyRequest
from app.domains.roles.schemas.roles import CreateCustomRoleRequest, UpdateCustomRoleRequest
from app.domains.service_accounts.schemas.service_accounts import CreateServiceAccountRequest
from app.models.permissions import OWNER_ONLY_PERMISSIONS, ROLE_PERMISSIONS, PermissionType

_MANAGE = PermissionType.model_credentials_manage.value
_VIEW = PermissionType.model_credentials_view.value


def _principal(**kwargs: Any) -> AuthenticatedPrincipal:
    data: dict[str, Any] = {
        "user_id": "user-1",
        "organization_id": None,
        "roles": ["member"],
        "auth_provider": "app",
    }
    data.update(kwargs)
    return AuthenticatedPrincipal(**data)


def _request() -> Request:
    return Request({"type": "http", "headers": []})


def test_only_owner_holds_the_permissions() -> None:
    for role, perms in ROLE_PERMISSIONS.items():
        held = OWNER_ONLY_PERMISSIONS & {str(p) for p in perms}
        assert held == (OWNER_ONLY_PERMISSIONS if role == "owner" else set())


async def test_owner_is_allowed() -> None:
    principal = _principal(roles=["owner"])
    check = require_owner_permission(_MANAGE)
    assert await check(_request(), principal, object()) is principal  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "role",
    ["admin", "developer", "member", "viewer", "billing_admin", "reviewer", "security_admin"],
)
async def test_other_roles_are_denied(role: str) -> None:
    with pytest.raises(HTTPException) as exc:
        await require_owner_permission(_MANAGE)(
            _request(),
            _principal(roles=[role]),
            object(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403
    assert "owner" in exc.value.detail


async def test_owner_role_without_the_permission_is_denied() -> None:
    with pytest.raises(HTTPException) as exc:
        await require_owner_permission("documents:nonexistent")(
            _request(),
            _principal(roles=["owner"]),
            object(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403
    assert exc.value.detail == "Insufficient permissions for requested operation"


@pytest.mark.parametrize(
    "extra",
    [
        {"api_key_id": "k", "api_key_permissions": frozenset({_MANAGE})},
        {"api_key_id": "k", "api_key_permissions": frozenset(), "auth_provider": "service_account"},
        {"api_key_id": "k"},
    ],
)
async def test_api_keys_and_service_accounts_are_denied(extra: dict[str, Any]) -> None:
    with pytest.raises(HTTPException) as exc:
        await require_owner_permission(_MANAGE)(
            _request(),
            _principal(roles=["owner"], **extra),
            object(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403


@pytest.mark.parametrize("permission", [_VIEW, _MANAGE])
def test_custom_role_cannot_be_created_or_updated_with_them(permission: str) -> None:
    with pytest.raises(ValidationError, match="reserved for the owner role"):
        CreateCustomRoleRequest(name="Keys", permissions=[permission])
    with pytest.raises(ValidationError, match="reserved for the owner role"):
        UpdateCustomRoleRequest(permissions=["documents:view", permission])
    assert CreateCustomRoleRequest(name="Ok", permissions=["documents:view"]).permissions


@pytest.mark.parametrize("permission", [_VIEW, _MANAGE])
def test_credentials_cannot_be_issued_the_permissions(permission: str) -> None:
    with pytest.raises(ValidationError, match="owner-only"):
        CreateApiKeyRequest(name="k", scopes=[permission])
    with pytest.raises(ValidationError, match="owner-only"):
        CreateServiceAccountRequest(name="s", scopes=[permission])


async def test_custom_role_with_owner_base_role_does_not_inherit_them() -> None:
    class _Result:
        def __init__(self, values: list[Any]) -> None:
            self._values = values

        def scalars(self) -> list[Any]:
            return self._values

        def scalar_one_or_none(self) -> Any:
            return self._values[0] if self._values else None

    class _Session:
        calls = 0

        async def execute(self, statement: Any) -> _Result:
            self.calls += 1
            return _Result([] if self.calls == 1 else ["owner"])

    permissions = await PermissionService._load_custom_role_permissions(
        _Session(),  # type: ignore[arg-type]
        uuid4(),
    )
    assert "documents:view" in permissions
    assert not OWNER_ONLY_PERMISSIONS & set(permissions)
