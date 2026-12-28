"""Shared fixtures for the *_cov HTTP route tests (org, users, tokens, client)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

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

from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User


async def make_org(db: AsyncSession) -> Organization:
    org = Organization(name=f"Org-{uuid4().hex[:6]}", slug=f"org-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def make_user(db: AsyncSession, org: Organization, role: str) -> User:
    user = User(
        email=f"{role}-{uuid4().hex[:6]}@example.com",
        hashed_password="x",
        organization_id=org.id,
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    await db.flush()
    return user


def auth_headers(user: User, org: Organization, role: str) -> dict[str, str]:
    settings.auth_provider = AuthProvider.app
    settings.app_auth_secret = SecretStr("test-secret")
    token = create_app_access_token(user_id=str(user.id), organization_id=str(org.id), role=role)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def db(db_session: AsyncSession) -> AsyncSession:
    return db_session


@pytest_asyncio.fixture
async def org(db: AsyncSession) -> Organization:
    return await make_org(db)


@pytest_asyncio.fixture
async def other_org(db: AsyncSession) -> Organization:
    return await make_org(db)


@pytest_asyncio.fixture
async def admin_user(db: AsyncSession, org: Organization) -> User:
    return await make_user(db, org, OrganizationRole.admin.value)


@pytest_asyncio.fixture
async def member_user(db: AsyncSession, org: Organization) -> User:
    return await make_user(db, org, OrganizationRole.member.value)


@pytest_asyncio.fixture
async def other_admin(db: AsyncSession, other_org: Organization) -> User:
    return await make_user(db, other_org, OrganizationRole.admin.value)


@pytest_asyncio.fixture
async def admin_h(admin_user: User, org: Organization) -> dict[str, str]:
    return auth_headers(admin_user, org, OrganizationRole.admin.value)


@pytest_asyncio.fixture
async def member_h(member_user: User, org: Organization) -> dict[str, str]:
    return auth_headers(member_user, org, OrganizationRole.member.value)


@pytest_asyncio.fixture
async def other_h(other_admin: User, other_org: Organization) -> dict[str, str]:
    return auth_headers(other_admin, other_org, OrganizationRole.admin.value)


@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncIterator[AsyncClient]:
    async def _override() -> AsyncIterator[AsyncSession]:
        yield db

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.pop(get_db_session, None)
