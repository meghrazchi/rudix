"""R17-09: owner-only organization_data permissions and access helpers."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request
from pydantic import ValidationError

from app.application.portability.org_data_api import PortabilityApiError
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.recent_auth import verify_recent_auth
from app.domains.api_keys.schemas.api_keys import CreateApiKeyRequest
from app.domains.roles.schemas.roles import CreateCustomRoleRequest, UpdateCustomRoleRequest
from app.domains.service_accounts.schemas.service_accounts import CreateServiceAccountRequest
from app.interfaces.http import portability_access as access
from app.models.permissions import (
    OWNER_ONLY_PERMISSIONS,
    PERMISSION_CATALOG,
    ROLE_PERMISSIONS,
    PermissionType,
)

PERMISSIONS = ["organization_data:export", "organization_data:import"]


def principal(**kwargs: Any) -> AuthenticatedPrincipal:
    data: dict[str, Any] = {
        "user_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "roles": ["owner"],
        "auth_provider": "app",
    }
    data.update(kwargs)
    return AuthenticatedPrincipal(**data)


def request(headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request({"type": "http", "headers": headers or []})


def test_only_the_owner_holds_the_permissions() -> None:
    assert set(PERMISSIONS) <= OWNER_ONLY_PERMISSIONS
    assert {p["permission"] for p in PERMISSION_CATALOG} >= set(PERMISSIONS)
    for role, held in ROLE_PERMISSIONS.items():
        has = {str(p) for p in held} & set(PERMISSIONS)
        assert has == (set(PERMISSIONS) if role == "owner" else set())
    assert PermissionType.organization_data_export.value == PERMISSIONS[0]


@pytest.mark.parametrize("permission", PERMISSIONS)
def test_custom_roles_and_credentials_cannot_carry_them(permission: str) -> None:
    with pytest.raises(ValidationError, match="reserved for the owner role"):
        CreateCustomRoleRequest(name="Exporter", permissions=[permission])
    with pytest.raises(ValidationError, match="reserved for the owner role"):
        UpdateCustomRoleRequest(permissions=["documents:view", permission])
    with pytest.raises(ValidationError, match="owner-only"):
        CreateApiKeyRequest(name="k", scopes=[permission])
    with pytest.raises(ValidationError, match="owner-only"):
        CreateServiceAccountRequest(name="s", scopes=[permission])


@pytest.mark.parametrize("permission", PERMISSIONS)
@pytest.mark.parametrize(
    "extra",
    [
        {"roles": ["admin"]},
        {"roles": ["custom"]},
        {"api_key_id": "k", "api_key_permissions": frozenset(PERMISSIONS)},
        {"api_key_id": "k", "auth_provider": "service_account", "roles": []},
    ],
)
async def test_non_owner_principals_are_refused(permission: str, extra: dict[str, Any]) -> None:
    with pytest.raises(HTTPException) as exc:
        await require_owner_permission(permission)(
            request(),
            principal(**extra),
            object(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403


async def test_exempt_principals_skip_the_reauthentication_check() -> None:
    external = principal(auth_provider="clerk")
    await verify_recent_auth(request(), external, object(), "x")  # type: ignore[arg-type]


def test_context_helpers() -> None:
    assert access.organization_id(principal(organization_id=str(uuid4())))
    for bad in (principal(organization_id="nope"), principal(organization_id=None)):
        with pytest.raises(HTTPException) as exc:
            access.organization_id(bad)
        assert exc.value.status_code == 403
    with pytest.raises(HTTPException):
        access.user_id(principal(user_id="nope"))
    assert access.user_id(principal())
    req = request([(b"x-request-id", b"abc")])
    assert access.request_id(req) == "abc"
    req.state.request_id = "state-id"
    assert access.request_id(req) == "state-id"


def test_raise_api_uses_the_safe_payload() -> None:
    error = PortabilityApiError(409, "c", "m", {"k": 1})
    with pytest.raises(HTTPException) as exc:
        access.raise_api(error)
    assert exc.value.detail == {"code": "c", "message": "m", "k": 1}
