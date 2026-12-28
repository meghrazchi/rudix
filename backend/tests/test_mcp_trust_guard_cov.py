import os
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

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

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.mcp import trust_guard
from app.mcp.trust_guard import (
    PayloadTooLarge,
    apply_org_mcp_output_policy,
    enforce_org_mcp_prompt_policy,
    enforce_org_mcp_resource_policy,
    enforce_org_mcp_tool_policy,
    load_org_mcp_policy,
)
from app.models.mcp_policy import OrgMCPPolicy


def _principal(*roles: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id="u1", organization_id="o1", roles=list(roles), auth_provider="app"
    )


def _policy(**overrides: Any) -> OrgMCPPolicy:
    values: dict[str, Any] = {
        "organization_id": uuid4(),
        "enabled": True,
        "allowed_tools": None,
        "allowed_resources": None,
        "allowed_prompts": None,
        "allowed_roles": None,
        "redact_document_text": False,
        "max_chunk_chars": None,
        "max_request_bytes": None,
        "max_response_bytes": None,
    }
    values.update(overrides)
    return OrgMCPPolicy(**values)


def test_none_policy_is_permissive_everywhere() -> None:
    p = _principal("member")
    enforce_org_mcp_tool_policy(
        policy=None, principal=p, tool_name="t", internal_tool_name="i", arguments=None
    )
    enforce_org_mcp_resource_policy(policy=None, principal=p, resource="r")
    enforce_org_mcp_prompt_policy(policy=None, principal=p, prompt_name="x")
    out = {"items": [{"text": "raw"}]}
    assert apply_org_mcp_output_policy(policy=None, output=out) is out


def test_disabled_policy_blocks_all_surfaces() -> None:
    policy = _policy(enabled=False)
    p = _principal("owner")
    with pytest.raises(AuthorizationError, match="disabled"):
        enforce_org_mcp_tool_policy(
            policy=policy, principal=p, tool_name="t", internal_tool_name="i", arguments={}
        )
    with pytest.raises(AuthorizationError, match="disabled"):
        enforce_org_mcp_resource_policy(policy=policy, principal=p, resource="r")
    with pytest.raises(AuthorizationError, match="disabled"):
        enforce_org_mcp_prompt_policy(policy=policy, principal=p, prompt_name="x")


def test_role_allowlist() -> None:
    policy = _policy(allowed_roles=["admin"])
    enforce_org_mcp_prompt_policy(policy=policy, principal=_principal(" Admin "), prompt_name="x")
    for roles in ((), ("member",), (" ",)):
        with pytest.raises(AuthorizationError, match="role is not allowed"):
            enforce_org_mcp_prompt_policy(
                policy=policy, principal=_principal(*roles), prompt_name="x"
            )
    # A later role in the list is enough.
    enforce_org_mcp_prompt_policy(
        policy=policy, principal=_principal("member", "admin"), prompt_name="x"
    )


def test_tool_allowlist_accepts_public_or_internal_name() -> None:
    policy = _policy(allowed_tools=["internal_search"])
    p = _principal("member")
    enforce_org_mcp_tool_policy(
        policy=policy,
        principal=p,
        tool_name="public",
        internal_tool_name="internal_search",
        arguments={"q": 1},
    )
    with pytest.raises(AuthorizationError, match="Tool is not allowed"):
        enforce_org_mcp_tool_policy(
            policy=policy,
            principal=p,
            tool_name="public",
            internal_tool_name="other",
            arguments=None,
        )


def test_tool_request_size_limit() -> None:
    policy = _policy(max_request_bytes=256)
    p = _principal("member")
    enforce_org_mcp_tool_policy(
        policy=policy, principal=p, tool_name="t", internal_tool_name="t", arguments={"q": "a"}
    )
    with pytest.raises(PayloadTooLarge) as exc:
        enforce_org_mcp_tool_policy(
            policy=policy,
            principal=p,
            tool_name="t",
            internal_tool_name="t",
            arguments={"q": "x" * 1000},
        )
    assert exc.value.direction == "request" and exc.value.limit == 256


def test_resource_allowlist_prefix_and_exact_matching() -> None:
    p = _principal("member")
    policy = _policy(allowed_resources=["rudix://documents/*", "rag://exact"])
    enforce_org_mcp_resource_policy(policy=policy, principal=p, resource="documents/abc")
    enforce_org_mcp_resource_policy(policy=policy, principal=p, resource="exact")
    enforce_org_mcp_resource_policy(policy=policy, principal=p, resource="rudix://documents/9")
    with pytest.raises(AuthorizationError, match="Resource is not allowed"):
        enforce_org_mcp_resource_policy(policy=policy, principal=p, resource="chunks/abc")


def test_prompt_allowlist() -> None:
    policy = _policy(allowed_prompts=["summarize"])
    p = _principal("member")
    enforce_org_mcp_prompt_policy(policy=policy, principal=p, prompt_name="summarize")
    with pytest.raises(AuthorizationError, match="Prompt is not allowed"):
        enforce_org_mcp_prompt_policy(policy=policy, principal=p, prompt_name="other")


def test_output_policy_redacts_text_and_citation_snippets() -> None:
    policy = _policy(redact_document_text=True, max_chunk_chars=None)
    output = {
        "items": [{"preview": "secret", "text": "secret", "id": "1"}, "plain", {"count": 1}],
        "citations": [{"snippet": "secret", "document_id": "d"}, "c"],
        "other": 1,
    }
    result = apply_org_mcp_output_policy(policy=policy, output=output)
    placeholder = "[content redacted by MCP trust policy]"
    assert result["items"][0] == {"preview": placeholder, "text": placeholder, "id": "1"}
    assert result["items"][1] == "plain" and result["items"][2] == {"count": 1}
    assert result["citations"][0] == {"snippet": placeholder, "document_id": "d"}
    assert result["citations"][1] == "c"
    assert output["items"][0]["text"] == "secret"  # input is not mutated


def test_output_policy_truncates_and_enforces_response_size() -> None:
    policy = _policy(max_chunk_chars=100)
    result = apply_org_mcp_output_policy(policy=policy, output={"items": [{"content": "a" * 150}]})
    assert result["items"][0]["content"].startswith("a" * 100)
    assert result["items"][0]["content"].endswith("[truncated by MCP trust policy]")

    tight = _policy(max_response_bytes=256, max_chunk_chars=100)
    with pytest.raises(PayloadTooLarge) as exc:
        apply_org_mcp_output_policy(
            policy=tight, output={"items": [{"id": str(i)} for i in range(100)]}
        )
    assert exc.value.direction == "response"


@pytest.mark.asyncio
async def test_load_policy_none_and_invalid_ids() -> None:
    assert await load_org_mcp_policy(None) is None
    assert await load_org_mcp_policy("") is None
    assert await load_org_mcp_policy("not-a-uuid") is None


@pytest.mark.asyncio
async def test_load_policy_reads_row_and_swallows_errors(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = uuid4()

    @asynccontextmanager
    async def factory() -> Any:
        yield db_session

    monkeypatch.setattr(trust_guard, "SessionLocal", factory)

    async def fake_get(session: Any, *, organization_id: Any) -> Any:
        return _policy(organization_id=organization_id, allowed_tools=["a"])

    monkeypatch.setattr(trust_guard._policy_repo, "get", fake_get)
    loaded = await load_org_mcp_policy(str(org))
    assert loaded is not None and loaded.organization_id == org
    assert loaded.allowed_tools == ["a"]

    async def boom(session: Any, *, organization_id: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(trust_guard._policy_repo, "get", boom)
    assert await load_org_mcp_policy(str(org)) is None
