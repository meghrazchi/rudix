"""Coverage round 2 for app.auth.dependencies (feature guard, document access, permissions)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request

from app.auth import dependencies as dep
from app.auth.models import AuthenticatedPrincipal


def _principal(**kwargs: Any) -> AuthenticatedPrincipal:
    data: dict[str, Any] = {
        "user_id": "user-1",
        "organization_id": str(uuid4()),
        "roles": ["member"],
        "auth_provider": "app",
    }
    data.update(kwargs)
    return AuthenticatedPrincipal(**data)


def _request() -> Request:
    return Request({"type": "http", "headers": []})


async def test_require_feature_guards_organization_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    check = dep.require_feature("beta_flag")
    for org, detail in ((None, "No active organization context"), ("nope", "invalid")):
        with pytest.raises(HTTPException) as exc:
            await check(_principal(organization_id=org), object())  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert detail in exc.value.detail

    from app.domains.admin.services.feature_flag_service import FeatureFlagService

    seen: list[tuple[Any, str]] = []
    state = {"enabled": False}

    async def _is_enabled(self: Any, db: Any, *, organization_id: Any, flag_name: str) -> bool:
        seen.append((organization_id, flag_name))
        return state["enabled"]

    monkeypatch.setattr(FeatureFlagService, "is_enabled", _is_enabled)
    principal = _principal()
    with pytest.raises(HTTPException) as exc:
        await check(principal, object())  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert exc.value.detail == "Feature 'beta_flag' is not enabled for this organization"
    state["enabled"] = True
    assert await check(principal, object()) is None  # type: ignore[arg-type]
    assert seen[-1] == (seen[0][0], "beta_flag")


async def test_require_permission_short_circuits() -> None:
    principal = _principal()
    open_check = dep.require_permission("  ", "")
    assert await open_check(_request(), principal, object()) is principal  # type: ignore[arg-type]

    keyed = _principal(api_key_permissions=frozenset({"documents:read"}))
    check = dep.require_permission("documents:read")
    assert await check(_request(), keyed, object()) is keyed  # type: ignore[arg-type]
    denied = dep.require_permission("documents:write")
    with pytest.raises(HTTPException) as exc:
        await denied(_request(), keyed, object())  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert exc.value.detail == "API key does not have the required scopes"


async def test_require_permission_resolves_role_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Permissions:
        granted: frozenset[str] = frozenset({"documents:read"})

        async def get_user_permissions(self, db: Any, **kwargs: Any) -> frozenset[str]:
            assert kwargs["custom_role_id"] is None
            return self.granted

    permissions = _Permissions()
    monkeypatch.setattr(dep, "_permission_service", permissions)
    # no organisation on the principal: nothing is looked up in the database
    nowhere = _principal(organization_id=None)
    allowed = dep.require_permission("documents:read")
    assert await allowed(_request(), nowhere, object()) is nowhere  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as exc:
        await dep.require_permission("documents:delete")(_request(), nowhere, object())  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert exc.value.detail == "Insufficient permissions for requested operation"

    # a malformed user id falls back to no custom role lookup
    malformed = _principal(user_id="not-a-uuid")
    assert await allowed(_request(), malformed, object()) is malformed  # type: ignore[arg-type]


async def test_require_document_access(monkeypatch: pytest.MonkeyPatch) -> None:
    organization_id = uuid4()
    document = SimpleNamespace(id=uuid4())
    calls: list[Any] = []

    class _Repo:
        found: Any = None

        async def get_document(self, db: Any, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return self.found

    repo = _Repo()
    monkeypatch.setattr(dep, "_document_repository", repo)
    principal = _principal(organization_id=str(organization_id))
    with pytest.raises(HTTPException) as exc:
        await dep.require_document_access(str(document.id), principal, object())  # type: ignore[arg-type]
    assert exc.value.status_code == 404
    assert exc.value.detail == "Document not found"
    assert calls[0]["organization_id"] == organization_id

    repo.found = document
    assert await dep.require_document_access(str(document.id), principal, object()) is document  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc:
        await dep.require_document_access(
            str(document.id),
            _principal(organization_id=None),
            object(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403
