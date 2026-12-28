"""Principal, UUID and request-id helpers copied across more HTTP adapter modules."""

import importlib
import os
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from starlette.datastructures import Headers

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


def _fn(module: str, name: str) -> Callable[..., Any]:
    return getattr(importlib.import_module(f"app.interfaces.http.{module}"), name)


def _principal(**overrides: object) -> Any:
    base: dict[str, object] = {
        "organization_id": str(uuid4()),
        "user_id": str(uuid4()),
        "roles": ["admin"],
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _request(state_rid: object = None, header: str | None = None) -> Any:
    state = SimpleNamespace() if state_rid is None else SimpleNamespace(request_id=state_rid)
    headers = Headers({"x-request-id": header} if header else {})
    return SimpleNamespace(state=state, headers=headers)


# (module, helper) pairs that reject a missing or malformed organization with 403.
_ORG_HELPERS = [
    ("admin_status", "_org_id"),
    ("admin_webhooks", "_org_id"),
    ("failed_jobs", "_organization_id"),
    ("safety_evals", "_org_id"),
    ("admin_sso", "_principal_organization_id"),
    ("admin_troubleshooting_bundle", "_get_org_id"),
    ("prompt_templates", "_org_id"),
    ("verified_answers", "_org_id"),
    ("ab_testing", "_org_id"),
    ("admin_ai_response_policy", "_org_id"),
    ("quality_gates", "_org_id"),
    ("admin_graph_observability", "_organization_id"),
    ("admin_org_memory", "_org_id"),
    ("admin_access_debugger", "_org_id"),
    ("bots", "_organization_id"),
    ("evaluation_sets", "_organization_id_from_principal"),
    ("evaluations", "_organization_id_from_principal"),
    ("admin_freshness", "_org_id"),
    ("analytics", "_organization_id_from_principal"),
    ("feature_flags", "_org_id"),
    ("admin_usage_stage_costs", "_org_id"),
    ("admin_vector_index", "_org_id"),
]

# helpers that raise 403 for a malformed user id
_USER_STRICT = [
    ("admin_webhooks", "_user_id"),
    ("safety_evals", "_user_id"),
    ("admin_sso", "_principal_user_id"),
    ("admin_troubleshooting_bundle", "_get_actor_id"),
    ("prompt_templates", "_user_id"),
    ("verified_answers", "_user_id"),
    ("ab_testing", "_user_id"),
    ("admin_ai_response_policy", "_user_id"),
    ("quality_gates", "_user_id"),
    ("admin_org_memory", "_user_id"),
    ("admin_access_debugger", "_actor_id"),
    ("bots", "_user_id"),
    ("evaluation_sets", "_user_id_from_principal"),
]

# helpers that tolerate a missing or malformed user id by returning None
_USER_OPTIONAL = [
    ("admin_status", "_user_id"),
    ("failed_jobs", "_principal_user_id"),
    ("admin_graph_entities", "_user_id"),
    ("admin_graph_relations", "_user_id"),
]

_PARSE_UUID = [
    ("verified_answers", "Answer"),
    ("ab_testing", "Experiment"),
    ("admin_ai_response_policy", "Policy"),
    ("quality_gates", "Gate"),
    ("admin_org_memory", "Memory"),
]

_REQUEST_ID = [
    "evaluation_sets",
    "admin_agent_policy",
    "admin_api_keys",
    "admin_conflicts",
    "admin_service_accounts",
    "quotas",
    "rag_profiles",
    "admin_webhooks",
    "safety_evals",
    "prompt_templates",
    "verified_answers",
    "ab_testing",
    "admin_ai_response_policy",
    "quality_gates",
    "admin_org_memory",
    "bots",
]


@pytest.mark.parametrize(("module", "name"), _ORG_HELPERS)
def test_org_helper_forbids_missing_and_malformed_organization(module: str, name: str) -> None:
    helper = _fn(module, name)
    org_id = uuid4()
    assert helper(_principal(organization_id=str(org_id))) == org_id
    for bad in (None, "not-a-uuid"):
        with pytest.raises(HTTPException) as exc:
            helper(_principal(organization_id=bad))
        assert exc.value.status_code == 403
        assert "organization" in str(exc.value.detail).lower()


@pytest.mark.parametrize(("module", "name"), _USER_STRICT)
def test_user_helper_forbids_malformed_user(module: str, name: str) -> None:
    helper = _fn(module, name)
    user_id = uuid4()
    assert helper(_principal(user_id=str(user_id))) == user_id
    with pytest.raises(HTTPException) as exc:
        helper(_principal(user_id="not-a-uuid"))
    assert exc.value.status_code == 403
    assert "invalid" in str(exc.value.detail).lower()


@pytest.mark.parametrize(("module", "name"), _USER_OPTIONAL)
def test_optional_user_helper_returns_none_when_unusable(module: str, name: str) -> None:
    helper = _fn(module, name)
    user_id = uuid4()
    assert helper(_principal(user_id=str(user_id))) == user_id
    assert helper(_principal(user_id="not-a-uuid")) is None
    assert helper(_principal(user_id=None)) is None


@pytest.mark.parametrize(("module", "label"), _PARSE_UUID)
def test_parse_uuid_helper_maps_malformed_ids_to_404(module: str, label: str) -> None:
    helper = _fn(module, "_parse_uuid")
    valid = uuid4()
    assert helper(str(valid), label) == valid
    with pytest.raises(HTTPException) as exc:
        helper("bad", label)
    assert (exc.value.status_code, exc.value.detail) == (404, f"{label} not found")


def test_graph_org_helper_rejects_missing_and_malformed_organization() -> None:
    for module in ("admin_graph_entities", "admin_graph_relations"):
        helper = _fn(module, "_org_id")
        org_id = uuid4()
        assert helper(_principal(organization_id=str(org_id))) == org_id
        for bad in (None, "nope"):
            with pytest.raises(HTTPException) as exc:
                helper(_principal(organization_id=bad))
            assert (exc.value.status_code, exc.value.detail) == (
                403,
                "invalid_organization_context",
            )


@pytest.mark.parametrize("module", _REQUEST_ID)
def test_request_id_helper_prefers_state_then_header(module: str) -> None:
    mod = importlib.import_module(f"app.interfaces.http.{module}")
    helper = getattr(mod, "_request_id", None) or mod._request_id_from_request
    assert helper(_request(state_rid="rid-state", header="rid-header")) == "rid-state"
    assert helper(_request(state_rid="   ", header="rid-header")) == "rid-header"
    assert helper(_request()) is None


def test_access_debugger_request_id_generates_when_absent() -> None:
    helper = _fn("admin_access_debugger", "_request_id")
    assert helper(_request(state_rid="rid-state")) == "rid-state"
    assert helper(_request(header="rid-header")) == "rid-header"
    generated = helper(_request())
    assert str(UUID(generated)) == generated


def test_safety_eval_run_id_parser_returns_404_for_malformed_id() -> None:
    helper = _fn("safety_evals", "_parse_run_id")
    valid = uuid4()
    assert helper(str(valid)) == valid
    with pytest.raises(HTTPException) as exc:
        helper("bad")
    assert (exc.value.status_code, exc.value.detail) == (404, "Safety eval run not found")


def test_feedback_review_require_admin_validates_context() -> None:
    helper = _fn("feedback_review", "_require_admin")
    user_id, org_id = uuid4(), uuid4()
    principal = _principal(user_id=str(user_id), organization_id=str(org_id))
    assert helper(principal) == (user_id, org_id)
    with pytest.raises(HTTPException) as no_org:
        helper(_principal(organization_id=None))
    assert no_org.value.status_code == 403
    assert no_org.value.detail == "No active organization context for principal"
    with pytest.raises(HTTPException) as bad:
        helper(_principal(user_id="x"))
    assert bad.value.status_code == 403
    assert bad.value.detail == "Principal identity context is invalid"


def test_graph_observability_date_range_validation() -> None:
    from datetime import date

    resolve = _fn("admin_graph_observability", "_resolve_date_range")
    with pytest.raises(HTTPException) as reversed_range:
        resolve(date(2025, 2, 2), date(2025, 2, 1))
    assert reversed_range.value.status_code == 400
    assert reversed_range.value.detail == "from must be less than or equal to to"
    with pytest.raises(HTTPException) as too_long:
        resolve(date(2020, 1, 1), date(2025, 1, 1))
    assert too_long.value.status_code == 400
    assert "exceeds maximum" in too_long.value.detail
    assert resolve(date(2025, 2, 1), date(2025, 2, 3)) == (date(2025, 2, 1), date(2025, 2, 3))


def test_feedback_review_parse_uuid_is_unprocessable() -> None:
    helper = _fn("feedback_review", "_parse_uuid")
    valid = uuid4()
    assert helper(str(valid), "Feedback") == valid
    with pytest.raises(HTTPException) as exc:
        helper("bad", "Feedback")
    assert (exc.value.status_code, exc.value.detail) == (422, "Invalid Feedback format")


def test_sso_request_id_reads_trimmed_header_only() -> None:
    helper = _fn("admin_sso", "_request_id")
    assert helper(_request(header="  rid-1 ")) == "rid-1"
    assert helper(_request(state_rid="ignored")) is None


@pytest.mark.parametrize("module", ["admin_graph_entities", "admin_graph_relations"])
def test_graph_request_id_comes_from_request_state(module: str) -> None:
    helper = _fn(module, "_request_id")
    assert helper(_request(state_rid="rid-state")) == "rid-state"
    assert helper(_request()) is None
