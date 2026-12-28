"""Principal/request-id helpers shared (by copy) across the HTTP adapter modules."""

import importlib
import os
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

_ORG_NAMES = ("_org_id", "_organization_id", "_organization_id_from_principal")
_USER_NAMES = ("_user_id", "_user_id_from_principal")
_REQ_NAMES = ("_request_id", "_request_id_from_request")

# modules whose org helper also rejects a malformed UUID with 403
_STRICT_ORG = [
    "admin_roles",
    "admin_permissions",
    "admin_portability",
    "admin_chunking_profiles",
    "model_profiles",
    "provider_observability",
    "connector_sync",
    "connector_discovery",
    "org_memory",
    "team_invitations",
    "admin_source_health",
    "query_analytics",
    "admin_feature_flags",
    "observability",
]
_STRICT_USER = [
    "admin_roles",
    "admin_permissions",
    "admin_portability",
    "admin_chunking_profiles",
    "model_profiles",
    "connector_sync",
    "connector_discovery",
    "org_memory",
    "team_invitations",
    "admin_feature_flags",
]
_ALL_ORG = [*_STRICT_ORG, "admin_metadata"]
_REQ_MODULES = [
    "admin_roles",
    "admin_permissions",
    "admin_portability",
    "admin_chunking_profiles",
    "admin_mcp",
    "model_profiles",
    "org_memory",
    "team_invitations",
    "admin_feature_flags",
]


def _fn(module: str, names: tuple[str, ...]) -> Callable[..., Any]:
    mod = importlib.import_module(f"app.interfaces.http.{module}")
    for name in names:
        if hasattr(mod, name):
            return getattr(mod, name)
    raise AssertionError(f"{module} has none of {names}")


def _principal(**overrides: object) -> Any:
    base: dict[str, object] = {
        "organization_id": str(uuid4()),
        "user_id": str(uuid4()),
        "roles": ["admin"],
    }
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("module", _ALL_ORG)
def test_org_helper_returns_uuid_and_rejects_missing_context(module: str) -> None:
    helper = _fn(module, _ORG_NAMES)
    org_id = uuid4()
    assert helper(_principal(organization_id=str(org_id))) == org_id
    for missing in (None,) if module != "admin_metadata" else (None, ""):
        with pytest.raises(HTTPException) as exc:
            helper(_principal(organization_id=missing))
        assert exc.value.status_code == 403
        assert "organization" in str(exc.value.detail).lower()


@pytest.mark.parametrize("module", _STRICT_ORG)
def test_org_helper_rejects_malformed_organization_id(module: str) -> None:
    helper = _fn(module, _ORG_NAMES)
    with pytest.raises(HTTPException) as exc:
        helper(_principal(organization_id="not-a-uuid"))
    assert exc.value.status_code == 403
    assert "organization" in str(exc.value.detail).lower()


@pytest.mark.parametrize("module", _STRICT_USER)
def test_user_helper_returns_uuid_and_rejects_malformed_user_id(module: str) -> None:
    helper = _fn(module, _USER_NAMES)
    user_id = uuid4()
    assert helper(_principal(user_id=str(user_id))) == user_id
    with pytest.raises(HTTPException) as exc:
        helper(_principal(user_id="not-a-uuid"))
    assert exc.value.status_code == 403
    assert "invalid" in str(exc.value.detail).lower()


def test_admin_mcp_org_and_user_helper() -> None:
    helper = _fn("admin_mcp", ("_org_and_user",))
    org_id, user_id = uuid4(), uuid4()
    principal = _principal(organization_id=str(org_id), user_id=str(user_id))
    assert helper(principal) == (org_id, user_id)
    for bad in (
        _principal(organization_id=None),
        _principal(organization_id="x"),
        _principal(user_id="x"),
    ):
        with pytest.raises(HTTPException) as exc:
            helper(bad)
        assert exc.value.status_code == 403


@pytest.mark.parametrize("module", _REQ_MODULES)
def test_request_id_helper_prefers_state_then_header(module: str) -> None:
    helper = _fn(module, _REQ_NAMES)
    from_state = SimpleNamespace(state=SimpleNamespace(request_id="rid-state"), headers={})
    blank_state = SimpleNamespace(
        state=SimpleNamespace(request_id="   "), headers={"x-request-id": "rid-header"}
    )
    neither = SimpleNamespace(state=SimpleNamespace(), headers={})
    assert helper(from_state) == "rid-state"
    assert helper(blank_state) == "rid-header"
    assert helper(neither) is None


def test_parse_uuid_helpers_return_404_for_malformed_ids() -> None:
    org_memory = importlib.import_module("app.interfaces.http.org_memory")
    invitations = importlib.import_module("app.interfaces.http.team_invitations")
    valid = uuid4()
    assert org_memory._parse_uuid(str(valid), "Memory") == valid
    assert invitations._parse_invitation_id(str(valid)) == valid
    with pytest.raises(HTTPException) as exc:
        org_memory._parse_uuid("bad", "Memory")
    assert (exc.value.status_code, exc.value.detail) == (404, "Memory not found")
    with pytest.raises(HTTPException) as exc2:
        invitations._parse_invitation_id("bad")
    assert (exc2.value.status_code, exc2.value.detail) == (404, "Invitation not found")


def test_model_profiles_parse_task_type_lists_valid_values_on_error() -> None:
    module = importlib.import_module("app.interfaces.http.model_profiles")
    first = next(iter(module.TaskType))
    assert module._parse_task_type(first.value) is first
    with pytest.raises(HTTPException) as exc:
        module._parse_task_type("not-a-task")
    assert exc.value.status_code == 422
    assert "Invalid task_type 'not-a-task'" in exc.value.detail
    assert first.value in exc.value.detail


def test_source_health_and_feature_flag_validators() -> None:
    health = importlib.import_module("app.interfaces.http.admin_source_health")
    flags = importlib.import_module("app.interfaces.http.admin_feature_flags")
    assert health._validate_source_type(None) is None
    valid = sorted(health._VALID_SOURCE_TYPES)[0]
    assert health._validate_source_type(valid) == valid
    with pytest.raises(HTTPException) as exc:
        health._validate_source_type("bogus")
    assert exc.value.status_code == 422
    assert "source_type must be one of" in exc.value.detail

    flags._validate_flag_name(sorted(flags.ALL_FLAG_NAMES)[0])
    with pytest.raises(HTTPException) as exc2:
        flags._validate_flag_name("no_such_flag")
    assert exc2.value.status_code == 404
    assert "Unknown feature flag" in exc2.value.detail
    assert isinstance(UUID(str(uuid4())), UUID)
