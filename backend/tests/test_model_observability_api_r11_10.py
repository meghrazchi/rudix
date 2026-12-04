"""``/model-credentials/observability`` (1.1.0, R11-10): an organization's own Langfuse.

Success (set, replace, read, remove), validation without echoing keys, host allowlist and
SSRF, every non-owner role and API keys refused, organization isolation, re-authentication,
the feature switch, encrypted storage and audit rows without keys, and the loader the trace
client pool uses (row-level security, allowlist recheck, decryption failure).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_api_key,
    seed_member,
    seed_org,
    seed_session_row,
)
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.recent_auth import REAUTH_HEADER
from app.core import egress_guard
from app.core import langfuse_org_pool as pool_module
from app.core.config import settings
from app.core.langfuse_org_pool import org_langfuse_pool
from app.core.settings.enums import LangfuseRedactionMode
from app.domains.model_provider.services import observability_settings
from app.main import app
from app.models.enums import OrganizationRole
from app.models.observability_settings import OrgObservabilitySettings
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

URL = f"{API}/model-credentials/observability"
HOST = "https://langfuse.example.com"
PUBLIC = "pk-lf-" + "Publ1cKey" * 3
SECRET = "sk-lf-" + "S3cr3tKey" * 3
BODY = {
    "host": HOST,
    "public_key": PUBLIC,
    "secret_key": SECRET,
    "redaction_mode": "none",
    "sample_rate": 0.8,
}


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_allowed_hosts", "langfuse.example.com")
    ring = SecretStr(f"k1:{Fernet.generate_key().decode()}")
    monkeypatch.setattr(settings, "model_credential_encryption_keys", ring)
    monkeypatch.setattr(settings, "auth_step_up_mode", "mfa_enrolled")
    monkeypatch.setattr(settings, "langfuse_redaction_mode", LangfuseRedactionMode.inputs)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 0.5)

    async def public(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(egress_guard, "_resolver", public)
    org_langfuse_pool.reset()
    yield
    org_langfuse_pool.reset()


class Member:
    def __init__(self, user: User, access: str) -> None:
        self.user = user
        self.access = access
        self.org_id: UUID = user.organization_id


async def _member(
    db_session: AsyncSession, role: OrganizationRole = OrganizationRole.owner
) -> Member:
    organization = await seed_org(db_session)
    user = await seed_member(db_session, organization=organization, role=role)
    access, _ = await seed_session_row(db_session, user, organization.id)
    return Member(user, access)


async def _reauth(client: AsyncClient, member: Member) -> dict[str, str]:
    response = await client.post(
        f"{API}/auth/reauthenticate", headers=bearer(member.access), json={"password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return bearer(member.access, **{REAUTH_HEADER: response.json()["reauth_token"]})


async def _put(client: AsyncClient, member: Member, body: dict[str, Any]) -> Any:
    return await client.put(URL, headers=await _reauth(client, member), json=body)


def _code(response: Any) -> str | None:
    detail = response.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


async def test_owner_sets_reads_replaces_and_removes_the_project(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    empty = await mfa_client.get(URL, headers=bearer(owner.access))
    assert empty.status_code == 200
    assert empty.json()["configured"] is False

    dropped: list[Any] = []
    original_drop = org_langfuse_pool.drop
    org_langfuse_pool.drop = lambda org: (dropped.append(org), original_drop(org))  # type: ignore[method-assign,func-returns-value]
    try:
        created = await _put(mfa_client, owner, BODY)
        assert created.status_code == 200, created.text
        body = created.json()
        assert (body["configured"], body["host"], body["public_key_last4"], body["version"]) == (
            True,
            HOST,
            PUBLIC[-4:],
            1,
        )
        # The platform floor: redaction "inputs" and sample rate 0.5 win.
        assert body["effective"] == {
            "redaction_mode": "inputs",
            "sample_rate": 0.5,
            "capture_input_output": True,
        }
        replaced = await _put(mfa_client, owner, {**BODY, "redaction_mode": "all"})
        assert replaced.json()["version"] == 2
        assert replaced.json()["effective"]["redaction_mode"] == "all"
        read = await mfa_client.get(URL, headers=bearer(owner.access))
        assert read.json()["version"] == 2
        for response in (created, replaced, read):
            assert SECRET not in response.text and PUBLIC not in response.text

        rows = list(
            (
                await db_session.execute(
                    select(OrgObservabilitySettings).where(
                        OrgObservabilitySettings.organization_id == owner.org_id
                    )
                )
            ).scalars()
        )
        assert len(rows) == 1
        assert SECRET not in rows[0].encrypted_langfuse_secret_key
        assert PUBLIC not in rows[0].encrypted_langfuse_public_key

        removed = await mfa_client.delete(URL, headers=await _reauth(mfa_client, owner))
        assert removed.status_code == 204
        again = await mfa_client.delete(URL, headers=await _reauth(mfa_client, owner))
        assert again.status_code == 404 and _code(again) == "not_found"
    finally:
        org_langfuse_pool.drop = original_drop  # type: ignore[method-assign]
    assert dropped == [owner.org_id] * 3

    audits = list(
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.organization_id == owner.org_id,
                    AuditLog.resource_type == "model_observability",
                )
            )
        ).scalars()
    )
    assert sorted(a.action for a in audits) == [
        "model_observability.removed",
        "model_observability.set",
        "model_observability.set",
    ]
    for audit in audits:
        assert SECRET not in str(audit.metadata_json) and PUBLIC not in str(audit.metadata_json)
        assert audit.metadata_json["host"] == HOST


async def test_racing_first_writes_get_a_safe_conflict(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    first = await _put(mfa_client, owner, BODY)
    assert first.status_code == 200
    headers = await _reauth(mfa_client, owner)

    async def not_seen_yet(session: AsyncSession, *, organization_id: UUID) -> None:
        # The second writer read before the first one committed: it inserts as well.
        return None

    original_get = observability_settings._repository.get
    monkeypatch.setattr(observability_settings._repository, "get", not_seen_yet)
    raced = await mfa_client.put(URL, headers=headers, json={**BODY, "redaction_mode": "all"})
    assert raced.status_code == 409 and _code(raced) == "conflict"
    assert SECRET not in raced.text and PUBLIC not in raced.text
    monkeypatch.setattr(observability_settings._repository, "get", original_get)
    read = await mfa_client.get(URL, headers=bearer(owner.access))
    assert (read.json()["version"], read.json()["redaction_mode"]) == (1, "none")


async def test_delete_shares_the_key_change_rate_limit() -> None:
    from app.interfaces.http import model_credentials_observability as routes

    def dependencies(method: str) -> set[Any]:
        [route] = [
            r
            for r in routes.router.routes
            if method in getattr(r, "methods", set()) and r.path == routes.router.prefix  # type: ignore[attr-defined]
        ]
        return {d.call for d in route.dependant.dependencies}  # type: ignore[attr-defined]

    assert routes._change_limit in dependencies("PUT")
    assert routes._change_limit in dependencies("DELETE")


@pytest.mark.parametrize(
    "host",
    [
        "https://evil.example.org",
        "http://langfuse.example.com",
        "https://user:pw@langfuse.example.com",
    ],
)
async def test_hosts_outside_the_allowlist_are_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    host: str,
) -> None:
    owner = await _member(db_session)
    response = await _put(mfa_client, owner, {**BODY, "host": host})
    assert response.status_code == 422 and _code(response) == "host_not_allowed"


async def test_allowlisted_host_resolving_privately_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    async def private(host: str, port: int) -> list[str]:
        return ["169.254.169.254"]

    monkeypatch.setattr(egress_guard, "_resolver", private)
    owner = await _member(db_session)
    response = await _put(mfa_client, owner, BODY)
    assert response.status_code == 422 and _code(response) == "host_not_allowed"


async def test_invalid_bodies_never_echo_the_keys(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    for body in (
        {**BODY, "secret_key": SECRET + " extra"},
        {**BODY, "sample_rate": 2},
        {**BODY, "redaction_mode": "some"},
        {**BODY, "unknown": 1},
    ):
        response = await _put(mfa_client, owner, body)
        assert response.status_code == 422, response.text
        assert SECRET not in response.text


async def test_missing_key_ring_is_a_safe_503(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    response = await _put(mfa_client, owner, BODY)
    assert response.status_code == 503 and _code(response) == "encryption_unavailable"


async def test_put_and_delete_need_reauthentication(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    put = await mfa_client.put(URL, headers=bearer(owner.access), json=BODY)
    delete = await mfa_client.delete(URL, headers=bearer(owner.access))
    assert put.status_code == 403 and delete.status_code == 403


@pytest.mark.parametrize(
    "role",
    [
        OrganizationRole.admin,
        OrganizationRole.member,
        OrganizationRole.viewer,
        *[role for role in OrganizationRole if role.value in {"developer", "billing_admin"}],
    ],
)
async def test_every_non_owner_role_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    role: OrganizationRole,
) -> None:
    caller = await _member(db_session, role)
    headers = bearer(caller.access)
    for call in (
        mfa_client.get(URL, headers=headers),
        mfa_client.put(URL, headers=headers, json=BODY),
        mfa_client.delete(URL, headers=headers),
    ):
        response = await call
        assert response.status_code == 403, response.text
        assert SECRET not in response.text


async def test_api_keys_are_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    raw = await seed_api_key(db_session, owner.org_id, owner.user, ["documents:read"])
    response = await mfa_client.get(URL, headers=bearer(raw))
    assert response.status_code in {401, 403}


async def test_owners_only_see_their_own_organization(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner_a = await _member(db_session)
    owner_b = await _member(db_session)
    assert (await _put(mfa_client, owner_a, BODY)).status_code == 200
    seen_by_b = await mfa_client.get(URL, headers=bearer(owner_b.access))
    assert seen_by_b.json()["configured"] is False
    removed_by_b = await mfa_client.delete(URL, headers=await _reauth(mfa_client, owner_b))
    assert removed_by_b.status_code == 404
    assert (await mfa_client.get(URL, headers=bearer(owner_a.access))).json()["configured"]


async def test_api_is_404_while_switched_off(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", False)
    response = await mfa_client.get(URL, headers=bearer(owner.access))
    assert response.status_code == 404 and _code(response) == "not_found"
    put = await _put(mfa_client, owner, BODY)
    assert put.status_code == 404


async def test_route_is_documented_and_invalid_principal_ids_are_safe() -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.interfaces.http import model_credentials_observability as routes

    schema = app.openapi()
    assert URL in schema["paths"]
    assert SECRET not in str(schema)
    bad = SimpleNamespace(organization_id="not-a-uuid", user_id="not-a-uuid")
    with pytest.raises(HTTPException) as caught:
        routes._org_id(bad)  # type: ignore[arg-type]
    assert caught.value.status_code == 403
    assert routes._user_id(bad) is None  # type: ignore[arg-type]


# --- loader used by the trace client pool ---------------------------------------------------


class _SessionFactory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> Any:
        session = self.session

        class _Context:
            async def __aenter__(self) -> AsyncSession:
                return session

            async def __aexit__(self, *_: Any) -> None:
                return None

        return _Context()


async def test_loader_decrypts_rechecks_host_and_hides_failures(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    factory = _SessionFactory(db_session)
    load = observability_settings.load_org_langfuse_config
    assert await load(owner.org_id, session_factory=factory) is None
    assert (await _put(mfa_client, owner, BODY)).status_code == 200
    config = await load(owner.org_id, session_factory=factory)
    assert config is not None
    assert (config.host, config.public_key, config.secret_key.get_secret_value()) == (
        HOST,
        PUBLIC,
        SECRET,
    )
    assert config.version == "1" and config.sample_rate == 0.8
    assert SECRET not in repr(config)

    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    assert await load(owner.org_id, session_factory=factory) is None
    monkeypatch.setattr(settings, "langfuse_org_allowed_hosts", "other.example.com")
    assert await load(owner.org_id, session_factory=factory) is None


async def test_default_session_factory_and_default_loader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.db.session import SessionLocal

    assert observability_settings._default_session_factory() is SessionLocal
    seen: list[Any] = []

    async def fake_load(organization_id: Any) -> None:
        seen.append(organization_id)

    monkeypatch.setattr(observability_settings, "load_org_langfuse_config", fake_load)
    owner_org = UUID(int=7)
    assert await pool_module._default_loader(owner_org) is None
    assert seen == [owner_org]
    created: dict[str, Any] = {}

    class FakeLangfuse:
        def __init__(self, **kwargs: Any) -> None:
            created.update(kwargs)

    import langfuse

    monkeypatch.setattr(langfuse, "Langfuse", FakeLangfuse)
    config = pool_module.OrgLangfuseConfig(
        host=HOST,
        public_key=PUBLIC,
        secret_key=SecretStr(SECRET),
        redaction_mode=LangfuseRedactionMode.none,
        sample_rate=1.0,
        capture_input_output=True,
        version="1",
    )
    pool_module._default_client_factory(config)
    assert (created["secret_key"], created["host"]) == (SECRET, HOST)
