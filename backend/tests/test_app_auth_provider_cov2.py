import os
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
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

from app.auth.errors import AuthenticationError, AuthorizationError
from app.auth.providers import app_provider as app_provider_module
from app.auth.providers.app_provider import AppAuthProvider
from app.auth.providers.base import BaseAuthProvider


def _request(**headers: str) -> Any:
    return SimpleNamespace(headers=Headers(headers))


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer    ", "token-only"])
def test_malformed_authorization_headers_are_rejected(header: str) -> None:
    with pytest.raises(AuthenticationError) as exc:
        AppAuthProvider._extract_bearer_token(_request(authorization=header))
    assert str(exc.value) == "Invalid authorization header"


def test_bearer_token_extraction() -> None:
    extract = AppAuthProvider._extract_bearer_token
    assert extract(_request(authorization="bearer  abc.def ")) == "abc.def"
    with pytest.raises(AuthenticationError, match="Missing bearer token"):
        extract(_request())


def test_blank_organization_header_is_rejected() -> None:
    resolve = AppAuthProvider._resolve_requested_org
    assert resolve(_request()) is None
    assert resolve(_request(**{"x-organization-id": " org-1 "})) == "org-1"
    with pytest.raises(AuthorizationError, match="x-organization-id header is invalid"):
        resolve(_request(**{"x-organization-id": "   "}))


def test_active_organization_selection_rules() -> None:
    select = AppAuthProvider._select_active_organization
    roles = {"org-a": "admin", "org-b": "member"}
    assert select(requested_org="org-b", default_org="org-a", organization_roles=roles) == (
        "org-b",
        "member",
    )
    with pytest.raises(AuthorizationError, match="Cross-organization access is not allowed"):
        select(requested_org="org-z", default_org="org-a", organization_roles=roles)
    # without a request the user's default organization wins
    assert select(requested_org=None, default_org="org-b", organization_roles=roles) == (
        "org-b",
        "member",
    )
    # a default without a membership falls back to the first membership
    assert select(requested_org=None, default_org="org-x", organization_roles=roles) == (
        "org-a",
        "admin",
    )


@pytest.mark.asyncio
async def test_unknown_subject_is_an_unknown_principal(db_session: AsyncSession) -> None:
    provider = AppAuthProvider()
    for subject_uuid, subject in ((uuid4(), "ignored"), (None, f"external-{uuid4().hex}")):
        with pytest.raises(AuthenticationError, match="Unknown principal"):
            await provider._load_snapshot(
                db_session, subject=subject, subject_uuid=subject_uuid, session_id=uuid4()
            )


@pytest.mark.asyncio
async def test_tokens_with_missing_or_malformed_session_claims_are_rejected(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = AppAuthProvider()
    request = _request(authorization="Bearer abc")
    for claims, message in (
        ({"sub": "u"}, "Token session is missing"),
        ({"sub": "u", "session_id": "   "}, "Token session is missing"),
        ({"sub": "u", "session_id": "not-a-uuid"}, "Token session is invalid"),
    ):
        monkeypatch.setattr(app_provider_module, "decode_app_access_token", lambda _t, c=claims: c)
        with pytest.raises(AuthenticationError, match=message):
            await provider.authenticate(request, db_session)


@pytest.mark.asyncio
async def test_base_provider_contract_is_abstract() -> None:
    class _Delegating(BaseAuthProvider):
        async def authenticate(self, request: Any, session: Any) -> Any:
            return await super().authenticate(request, session)

    with pytest.raises(TypeError):
        BaseAuthProvider()  # type: ignore[abstract]
    with pytest.raises(NotImplementedError):
        await _Delegating().authenticate(_request(), None)
