import os
import sys
import types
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

from app.domains.mcp.repository import MCPPolicyRepository
from app.mcp import dependencies
from app.mcp.dependencies import (
    MCPSDKUnavailableError,
    build_streamable_http_app,
    get_http_headers_from_context,
)

# ---- MCPPolicyRepository -------------------------------------------------


@pytest.mark.asyncio
async def test_get_returns_none_and_default_is_disabled_read_only(
    db_session: AsyncSession,
) -> None:
    repo = MCPPolicyRepository()
    org = uuid4()
    assert await repo.get(db_session, organization_id=org) is None
    default = await repo.get_or_default(db_session, organization_id=org)
    assert default.organization_id == org
    assert default.enabled is False and default.read_only is True
    assert default.redact_document_text is True
    assert default.rate_limit_requests == 30 and default.rate_limit_window_seconds == 60
    # The default is a transient object; it must not have been persisted.
    assert await repo.get(db_session, organization_id=org) is None


@pytest.mark.asyncio
async def test_upsert_creates_then_updates_and_distinguishes_null_from_unset(
    db_session: AsyncSession,
) -> None:
    repo = MCPPolicyRepository()
    org, other_org, user = uuid4(), uuid4(), uuid4()
    created = await repo.upsert(
        db_session,
        organization_id=org,
        updated_by_user_id=user,
        enabled=True,
        read_only=False,
        allowed_tools=["search"],
        capabilities_owner=["a"],
        capabilities_admin=["b"],
        capabilities_member=["c"],
        capabilities_viewer=["d"],
        rate_limit_enabled=False,
        rate_limit_requests=5,
        rate_limit_window_seconds=10,
        allowed_resources=["r*"],
        allowed_prompts=["p"],
        allowed_collections=["c1"],
        allowed_roles=["admin"],
        redact_document_text=False,
        max_chunk_chars=500,
        max_request_bytes=1024,
        max_response_bytes=2048,
    )
    await db_session.commit()
    assert created.enabled is True and created.read_only is False
    assert created.updated_by_user_id == user
    assert created.allowed_tools == ["search"] and created.capabilities_viewer == ["d"]
    assert created.rate_limit_enabled is False and created.rate_limit_requests == 5
    assert created.max_response_bytes == 2048 and created.redact_document_text is False

    # Explicit None clears a field; omitted fields stay untouched.
    updated = await repo.upsert(
        db_session, organization_id=org, allowed_tools=None, max_chunk_chars=None, enabled=False
    )
    assert updated.id == created.id
    assert updated.allowed_tools is None and updated.max_chunk_chars is None
    assert updated.enabled is False
    assert updated.allowed_resources == ["r*"] and updated.max_request_bytes == 1024
    assert updated.updated_by_user_id == user

    # Policies are per-organization.
    assert await repo.get(db_session, organization_id=other_org) is None
    other = await repo.upsert(db_session, organization_id=other_org)
    assert other.id != created.id and other.allowed_resources is None
    existing = await repo.get_or_default(db_session, organization_id=org)
    assert existing.id == created.id


# ---- dependencies --------------------------------------------------------


def _install_fake_http_module(monkeypatch: pytest.MonkeyPatch, get_http_headers: Any) -> None:
    pkg = types.ModuleType("mcp.server.fastmcp.dependencies")
    if get_http_headers is not None:
        pkg.get_http_headers = get_http_headers  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp.dependencies", pkg)


def test_headers_normalized_to_lowercase_strings(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_http_module(monkeypatch, lambda include_all=False: {"X-Org-Id": "o1", "Auth": 5})
    assert get_http_headers_from_context() == {"x-org-id": "o1", "auth": "5"}


def test_headers_fall_back_when_signature_has_no_include_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_http_module(monkeypatch, lambda: {"A": "b"})
    assert get_http_headers_from_context() == {"a": "b"}


def test_headers_empty_when_getter_raises_or_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(include_all: bool = False) -> dict[str, str]:
        raise RuntimeError("no request context")

    _install_fake_http_module(monkeypatch, boom)
    assert get_http_headers_from_context() == {}
    _install_fake_http_module(monkeypatch, None)
    assert get_http_headers_from_context() == {}
    _install_fake_http_module(monkeypatch, "not-callable")
    assert get_http_headers_from_context() == {}


def test_headers_empty_when_module_import_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(dependencies.importlib, "import_module", fail)
    assert get_http_headers_from_context() == {}


class _HttpAppServer:
    def __init__(self, *, accepts_path: bool = True) -> None:
        self.accepts_path = accepts_path
        self.calls: list[Any] = []

    def http_app(self, *args: Any, **kwargs: Any) -> str:
        if kwargs and not self.accepts_path:
            raise TypeError("unexpected path")
        self.calls.append(kwargs)
        return "http-app"


class _StreamableServer:
    def __init__(self, *, accepts_path: bool = True) -> None:
        self.accepts_path = accepts_path

    def streamable_http_app(self, **kwargs: Any) -> Any:
        if kwargs and not self.accepts_path:
            raise TypeError("unexpected path")
        from fastapi import FastAPI

        return FastAPI()


def test_build_app_prefers_http_app_with_path() -> None:
    server = _HttpAppServer()
    assert build_streamable_http_app(server=server, path="/mcp") == "http-app"
    assert server.calls == [{"path": "/mcp"}]


def test_build_app_http_app_without_path_support_is_mounted() -> None:
    from fastapi import FastAPI

    class Server(_HttpAppServer):
        def http_app(self, *args: Any, **kwargs: Any) -> Any:
            if kwargs:
                raise TypeError("no path")
            return FastAPI()

    app = build_streamable_http_app(server=Server(), path="/mcp")
    assert isinstance(app, FastAPI)
    assert any(getattr(r, "path", None) == "/mcp" for r in app.routes)
    # Root paths are not wrapped.
    bare = build_streamable_http_app(server=Server(), path="/")
    assert not any(getattr(r, "path", None) == "/" and hasattr(r, "app") for r in bare.routes)


def test_build_app_falls_back_to_streamable_http_app() -> None:
    from fastapi import FastAPI

    app = build_streamable_http_app(server=_StreamableServer(), path="/mcp")
    assert isinstance(app, FastAPI)
    wrapped = build_streamable_http_app(server=_StreamableServer(accepts_path=False), path="/mcp")
    assert any(getattr(r, "path", None) == "/mcp" for r in wrapped.routes)
    bare = build_streamable_http_app(server=_StreamableServer(accepts_path=False), path="")
    assert isinstance(bare, FastAPI)


def test_build_app_without_factory_raises() -> None:
    with pytest.raises(MCPSDKUnavailableError, match="Streamable HTTP"):
        build_streamable_http_app(server=object(), path="/mcp")


def test_load_fastmcp_class_returns_class_or_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = types.ModuleType("mcp.server.fastmcp")

    class FastMCP:
        pass

    fake.FastMCP = FastMCP  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", fake)
    assert dependencies.load_fastmcp_class() is FastMCP

    monkeypatch.setitem(sys.modules, "mcp.server.fastmcp", None)
    with pytest.raises(MCPSDKUnavailableError, match="not installed"):
        dependencies.load_fastmcp_class()
