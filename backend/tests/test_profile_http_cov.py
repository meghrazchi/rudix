"""HTTP-level coverage for the /me profile routes."""

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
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

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.core.error_codes import OBJECT_STORAGE_UNAVAILABLE, OBJECT_STORAGE_UNAVAILABLE_MESSAGE
from app.db.session import get_db_session
from app.interfaces.http import profile as profile_http
from app.main import app
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
JPEG = b"\xff\xd8\xff" + b"0" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 32


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


async def _user(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.member, **fields: Any
) -> tuple[User, Organization]:
    org = Organization(name="Prof Org", slug=f"pr-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"pr-{uuid4().hex[:8]}",
        email=fields.pop("email", f"pr-{uuid4().hex[:6]}@example.com"),
        **fields,
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


class _FakeStorage:
    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []
        self.deletes: list[str] = []
        self.fail_delete = False

    async def put_object(self, client: object, **kwargs: Any) -> None:
        self.puts.append({**kwargs, "Body": kwargs["Body"].read()})

    async def delete_object(self, client: object, **kwargs: Any) -> None:
        if self.fail_delete:
            raise RuntimeError("storage down")
        self.deletes.append(kwargs["Key"])

    async def generate_presigned_url(self, client: object, op: str, **kwargs: Any) -> str:
        return f"https://signed.example/{kwargs['Params']['Key']}?exp={kwargs['ExpiresIn']}"


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _FakeStorage:
    fake = _FakeStorage()
    monkeypatch.setattr(profile_http, "get_object_storage_client", lambda **_: object())
    monkeypatch.setattr(profile_http.object_storage, "put_object", fake.put_object)
    monkeypatch.setattr(profile_http.object_storage, "delete_object", fake.delete_object)
    monkeypatch.setattr(
        profile_http.object_storage, "generate_presigned_url", fake.generate_presigned_url
    )
    return fake


# --- pure helpers -----------------------------------------------------------


def test_user_display_name_falls_back_to_email_local_part() -> None:
    named = User(email="a@b.c", display_name="Ada L.")
    dotted = User(email="grace.m.hopper@example.com", display_name=None)
    plain = User(email="solo@example.com", display_name=None)
    no_at = User(email="noat", display_name=None)
    assert profile_http._user_display_name(named) == "Ada L."
    assert profile_http._user_display_name(dotted) == "Grace M Hopper"
    assert profile_http._user_display_name(plain) == "Solo"
    assert profile_http._user_display_name(no_at) == "noat"


def test_parse_preferences_tolerates_garbage() -> None:
    assert profile_http._parse_preferences(User(preferences_json=None)) == {}
    assert profile_http._parse_preferences(User(preferences_json="{not json")) == {}
    assert profile_http._parse_preferences(User(preferences_json="[1, 2]")) == {}
    assert profile_http._parse_preferences(User(preferences_json='{"theme": "dark"}')) == {
        "theme": "dark"
    }


@pytest.mark.asyncio
async def test_resolve_avatar_url_handles_urls_keys_and_failures(
    monkeypatch: pytest.MonkeyPatch, storage: _FakeStorage
) -> None:
    assert await profile_http._resolve_avatar_url(User(avatar_url=None)) is None
    absolute = User(avatar_url="https://cdn.example/a.png")
    assert await profile_http._resolve_avatar_url(absolute) == "https://cdn.example/a.png"
    signed = await profile_http._resolve_avatar_url(User(avatar_url="avatars/u/a.png"))
    assert signed is not None
    assert signed.startswith("https://signed.example/avatars/u/a.png?exp=")

    async def _boom(*_: Any, **__: Any) -> str:
        raise RuntimeError("signing failed")

    monkeypatch.setattr(profile_http.object_storage, "generate_presigned_url", _boom)
    assert await profile_http._avatar_presigned_url("avatars/u/a.png") is None
    monkeypatch.setattr(profile_http, "get_object_storage_client", lambda **_: None)
    assert await profile_http._avatar_presigned_url("avatars/u/a.png") is None


# --- profile ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_and_patch_me(client: AsyncClient, db_session: AsyncSession) -> None:
    user, org = await _user(db_session, display_name=None, email="ada.lovelace@example.com")

    got = await client.get("/api/v1/me", headers=_h(user, org))
    assert got.status_code == 200
    assert got.json()["name"] == "Ada Lovelace"
    assert got.json()["email"] == "ada.lovelace@example.com"
    assert got.json()["avatar_url"] is None

    patched = await client.patch("/api/v1/me", json={"name": "  Ada  "}, headers=_h(user, org))
    assert patched.status_code == 200
    assert patched.json()["name"] == "Ada"

    for bad in ("   ", "x" * 201):
        rejected = await client.patch("/api/v1/me", json={"name": bad}, headers=_h(user, org))
        assert rejected.status_code == 422
        assert rejected.json()["detail"] == "Name must be between 1 and 200 characters."
    untouched = await client.patch("/api/v1/me", json={}, headers=_h(user, org))
    assert untouched.json()["name"] == "Ada"


# --- avatar ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_avatar_upload_replaces_previous_object_and_returns_signed_url(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    user, org = await _user(db_session, avatar_url="avatars/old/old.png")

    response = await client.post(
        "/api/v1/me/avatar",
        files={"file": ("me.webp", WEBP, "image/webp")},
        headers=_h(user, org),
    )
    assert response.status_code == 200, response.text
    assert storage.deletes == ["avatars/old/old.png"]
    assert len(storage.puts) == 1
    put = storage.puts[0]
    assert put["Key"].startswith(f"avatars/{user.id}/") and put["Key"].endswith(".webp")
    assert put["ContentType"] == "image/webp"
    assert put["Body"] == WEBP
    assert response.json()["avatar_url"].startswith("https://signed.example/avatars/")
    await db_session.refresh(user)
    assert user.avatar_url == put["Key"]

    for name, data, ctype in (("a.png", PNG, "image/png"), ("a.jpg", JPEG, "image/jpeg")):
        ok = await client.post(
            "/api/v1/me/avatar", files={"file": (name, data, ctype)}, headers=_h(user, org)
        )
        assert ok.status_code == 200


@pytest.mark.asyncio
async def test_avatar_upload_ignores_failure_to_delete_old_object(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    user, org = await _user(db_session, avatar_url="avatars/old/old.png")
    storage.fail_delete = True
    response = await client.post(
        "/api/v1/me/avatar", files={"file": ("a.png", PNG, "image/png")}, headers=_h(user, org)
    )
    assert response.status_code == 200
    assert len(storage.puts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ctype", "data", "status_code", "detail"),
    [
        ("image/gif", b"GIF89a....", 415, "Avatar must be PNG, JPEG, or WEBP."),
        ("image/png", b"", 400, "Empty file."),
        ("image/png", b"not a png at all", 400, "Invalid PNG file."),
        ("image/jpeg", b"not a jpeg", 400, "Invalid JPEG file."),
        ("image/webp", b"RIFFxxxxNOPE", 400, "Invalid WEBP file."),
        ("image/png", PNG + b"0" * (5 * 1024 * 1024), 413, "Avatar file exceeds the 5 MB limit."),
    ],
)
async def test_avatar_upload_validation(
    client: AsyncClient,
    db_session: AsyncSession,
    storage: _FakeStorage,
    ctype: str,
    data: bytes,
    status_code: int,
    detail: str,
) -> None:
    user, org = await _user(db_session)
    response = await client.post(
        "/api/v1/me/avatar", files={"file": ("f", data, ctype)}, headers=_h(user, org)
    )
    assert response.status_code == status_code
    assert response.json()["detail"] == detail
    assert storage.puts == []


@pytest.mark.asyncio
async def test_avatar_upload_without_object_storage_is_unavailable(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profile_http, "get_object_storage_client", lambda **_: None)
    user, org = await _user(db_session)
    response = await client.post(
        "/api/v1/me/avatar", files={"file": ("a.png", PNG, "image/png")}, headers=_h(user, org)
    )
    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": OBJECT_STORAGE_UNAVAILABLE,
        "message": OBJECT_STORAGE_UNAVAILABLE_MESSAGE,
    }
    refreshed = await db_session.get(User, user.id)
    assert refreshed is not None and refreshed.avatar_url is None


@pytest.mark.asyncio
async def test_remove_avatar_deletes_object_and_clears_field(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    user, org = await _user(db_session, avatar_url="avatars/u/x.png")
    storage.fail_delete = False
    response = await client.delete("/api/v1/me/avatar", headers=_h(user, org))
    assert response.status_code == 204
    assert storage.deletes == ["avatars/u/x.png"]
    await db_session.refresh(user)
    assert user.avatar_url is None

    external, ext_org = await _user(db_session, avatar_url="https://cdn.example/a.png")
    assert (
        await client.delete("/api/v1/me/avatar", headers=_h(external, ext_org))
    ).status_code == 204
    assert storage.deletes == ["avatars/u/x.png"]
    await db_session.refresh(external)
    assert external.avatar_url is None


# --- preferences ------------------------------------------------------------


@pytest.mark.asyncio
async def test_preferences_roundtrip_and_validation(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _user(db_session)
    empty = await client.get("/api/v1/me/preferences", headers=_h(user, org))
    assert empty.status_code == 200
    assert all(value is None for value in empty.json().values())

    updated = await client.patch(
        "/api/v1/me/preferences",
        json={
            "language": "de",
            "timezone": "Europe/Berlin",
            "date_format": "DD.MM.YYYY",
            "theme": "dark",
            "landing_page": "/chat",
            "keyboard_shortcut_hints": False,
            "email_notifications": True,
            "digest_frequency": "weekly",
        },
        headers=_h(user, org),
    )
    assert updated.status_code == 200
    assert updated.json()["keyboard_shortcut_hints"] is False
    assert updated.json()["digest_frequency"] == "weekly"
    await db_session.refresh(user)
    assert json.loads(user.preferences_json or "{}")["timezone"] == "Europe/Berlin"

    partial = await client.patch(
        "/api/v1/me/preferences", json={"theme": "light"}, headers=_h(user, org)
    )
    assert partial.json()["theme"] == "light"
    assert partial.json()["language"] == "de"
    reread = await client.get("/api/v1/me/preferences", headers=_h(user, org))
    assert reread.json()["theme"] == "light"

    bad_theme = await client.patch(
        "/api/v1/me/preferences", json={"theme": "neon"}, headers=_h(user, org)
    )
    bad_digest = await client.patch(
        "/api/v1/me/preferences", json={"digest_frequency": "hourly"}, headers=_h(user, org)
    )
    assert bad_theme.status_code == 422
    assert bad_theme.json()["detail"] == "theme must be one of: light, dark, system."
    assert bad_digest.status_code == 422
    assert "daily, weekly, never" in bad_digest.json()["detail"]


# --- sign out all / delete account -----------------------------------------


def _refresh_session(user: User, org: Organization) -> AuthRefreshSession:
    return AuthRefreshSession(
        organization_id=org.id,
        user_id=user.id,
        session_id=uuid4(),
        refresh_token_hash=uuid4().hex + uuid4().hex,
        refresh_token_jti=uuid4().hex,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )


@pytest.mark.asyncio
async def test_sign_out_all_revokes_only_callers_sessions(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _user(db_session)
    other, other_org = await _user(db_session)
    mine = _refresh_session(user, org)
    theirs = _refresh_session(other, other_org)
    db_session.add_all([mine, theirs])
    await db_session.commit()

    response = await client.post("/api/v1/me/sign-out-all", headers=_h(user, org))
    assert response.status_code == 204
    await db_session.refresh(mine)
    await db_session.refresh(theirs)
    assert mine.revoked_at is not None
    assert mine.revoked_reason == "sign_out_all"
    assert theirs.revoked_at is None


@pytest.mark.asyncio
async def test_delete_account_blocks_sole_owner_but_removes_regular_member(
    client: AsyncClient, db_session: AsyncSession, storage: _FakeStorage
) -> None:
    owner, owner_org = await _user(db_session, OrganizationRole.owner)
    member, org = await _user(db_session, avatar_url="avatars/m/a.png")
    session_row = _refresh_session(member, org)
    db_session.add(session_row)
    await db_session.commit()
    member_id = member.id
    blocked = await client.delete("/api/v1/me", headers=_h(owner, owner_org))
    assert blocked.status_code == 409
    assert "sole owner" in blocked.json()["detail"]
    assert await db_session.get(User, owner.id) is not None

    deleted = await client.delete("/api/v1/me", headers=_h(member, org))
    assert deleted.status_code == 204
    assert storage.deletes == ["avatars/m/a.png"]
    db_session.expire_all()
    assert await db_session.get(User, member_id) is None
