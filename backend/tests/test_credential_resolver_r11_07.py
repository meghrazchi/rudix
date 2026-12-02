"""Organization-aware credential resolution (1.1.0, R11-07): order, policy, secrets, invalid.

Runs the real ``CredentialResolver`` against the per-test SQLite database; the PostgreSQL
row-level security of the credential tables is covered by R11-02's tests.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.tenant_context import get_current_tenant_id
from app.domains.admin.schemas.governance import ProviderSecurityPolicy
from app.domains.ai.providers import credential_alerts
from app.domains.ai.providers.context import CredentialSource, ProviderContext
from app.domains.ai.providers.credential_resolver import (
    CredentialRef,
    CredentialResolver,
    OrgProviderResolutionState,
    ResolvedCredential,
    select_credential,
)
from app.domains.ai.providers.errors import ProviderNotAllowedError, ProviderNotConfiguredError
from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.models.feature_flags import OrgFeatureFlagOverride
from app.models.governance import OrganizationGovernancePolicy
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.provider_credential import OrgProviderCredential, OrgProviderCredentialEvent
from app.models.user import User
from app.shared.crypto.credential_cipher import CredentialCipher

KEY = Fernet.generate_key().decode()
ORG_KEY_A = "sk-org-a-0000000000000000AAAA"
repo = ProviderCredentialRepository()


class SessionFactory:
    """Hands the test session to the resolver without closing it."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.tenants: list[UUID | None] = []

    def __call__(self) -> SessionFactory:
        return self

    async def __aenter__(self) -> AsyncSession:
        self.tenants.append(get_current_tenant_id())
        return self.session

    async def __aexit__(self, *exc: object) -> None:
        return None


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "platform_key_fallback_enabled", True)
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k1:{KEY}"))


async def _org(db: AsyncSession, name: str = "Org") -> Organization:
    org = Organization(name=name, slug=f"r1107-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _credential(
    db: AsyncSession, org: Organization, provider: str = "openai", secret: str = ORG_KEY_A
) -> OrgProviderCredential:
    payload = CredentialCipher.for_model_credentials().encrypt(secret)
    return await repo.create(
        db,
        organization_id=org.id,
        provider=provider,
        label="main",
        encrypted_secret=payload.ciphertext,
        encryption_key_id=payload.key_id,
        encryption_algorithm=payload.algorithm,
        secret_fingerprint=payload.fingerprint,
        secret_last4=secret[-4:],
        base_url=None,
        actor_user_id=None,
    )


def _state(**kwargs: Any) -> OrgProviderResolutionState:
    return OrgProviderResolutionState(**kwargs)


def _ref(status: str = "active", version: int = 1) -> CredentialRef:
    return CredentialRef(id=uuid4(), version=version, status=status)


# --- resolution order (no I/O) -------------------------------------------------------------


def test_active_org_credential_wins() -> None:
    ref = _ref(version=3)
    resolved = select_credential(_state(credentials={"openai": ref}), "openai")
    assert resolved.source is CredentialSource.organization
    assert (resolved.credential_id, resolved.version) == (ref.id, 3)
    assert resolved.secret is None


def test_no_credential_uses_platform_key_when_allowed() -> None:
    assert select_credential(_state(), "anthropic").source is CredentialSource.platform


def test_own_keys_only_blocks_platform_fallback() -> None:
    with pytest.raises(ProviderNotConfiguredError) as caught:
        select_credential(_state(own_keys_only=True), "gemini")
    assert caught.value.reason == "no_credential"
    assert str(caught.value) == "provider_not_configured"


def test_platform_fallback_setting_off_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "platform_key_fallback_enabled", False)
    with pytest.raises(ProviderNotConfiguredError):
        select_credential(_state(), "openai")


def test_invalid_credential_never_falls_back_to_platform() -> None:
    with pytest.raises(ProviderNotConfiguredError) as caught:
        select_credential(_state(credentials={"openai": _ref("invalid")}), "openai")
    assert caught.value.reason == "credential_invalid"
    assert "openai" not in str(caught.value)


def test_local_provider_takes_no_org_key_even_with_own_keys_only() -> None:
    assert (
        select_credential(_state(own_keys_only=True), "local").source is CredentialSource.platform
    )


def test_governance_blocks_before_resolution() -> None:
    local_only = ProviderSecurityPolicy(local_only_mode=True)
    for provider in ("openai", "anthropic", "gemini"):
        with pytest.raises(ProviderNotAllowedError):
            select_credential(
                _state(provider_security=local_only, credentials={provider: _ref()}), provider
            )
    allow = ProviderSecurityPolicy(allowed_provider_profiles=["gemini"])
    with pytest.raises(ProviderNotAllowedError) as caught:
        select_credential(_state(provider_security=allow), "openai")
    # Code-only message: no provider name and no allow-list contents.
    assert str(caught.value) == "provider_not_allowed: not_in_allow_list"
    assert select_credential(_state(provider_security=allow), "gemini").source == "platform"


def test_resolved_credential_repr_hides_secret() -> None:
    credential = ResolvedCredential(
        provider="openai",
        source=CredentialSource.organization,
        secret=SecretStr(ORG_KEY_A),
    )
    assert ORG_KEY_A not in repr(credential)


# --- resolve against the database ---------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_reads_org_state_in_a_tenant_bound_session(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    credential = await _credential(db_session, org)
    db_session.add(
        OrgModelProviderSettings(
            organization_id=org.id,
            disabled_models=["gpt-old", ""],
            fallback_model="gpt-new",
            own_keys_only=True,
        )
    )
    db_session.add(
        OrganizationGovernancePolicy(
            organization_id=org.id,
            local_only_mode=False,
            cloud_fallback_allowed=False,
            allowed_provider_profiles_json=["openai", "anthropic"],
        )
    )
    await db_session.flush()
    factory = SessionFactory(db_session)
    resolver = CredentialResolver(session_factory=factory)
    ctx = ProviderContext(org.id, task_type="chat", request_id="req-1")

    route = await resolver.resolve(ctx, "openai")

    assert route.credential.source is CredentialSource.organization
    assert route.credential.credential_id == credential.id
    assert route.state is not None
    assert route.state.own_keys_only is True
    assert route.state.disabled_models == ["gpt-old"]
    assert route.state.fallback_model == "gpt-new"
    assert route.state.provider_security.allowed_provider_profiles == ["openai", "anthropic"]
    assert factory.tenants == [org.id]
    assert get_current_tenant_id() is None
    # own_keys_only and no anthropic key: refused with the safe error.
    with pytest.raises(ProviderNotConfiguredError):
        await resolver.resolve(ctx, "anthropic")
    # gemini is outside the allow list.
    with pytest.raises(ProviderNotAllowedError):
        await resolver.resolve(ctx, "gemini")


@pytest.mark.asyncio
async def test_resolve_without_any_rows_uses_platform(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    route = await resolver.resolve(ProviderContext(org.id), "openai")
    assert route.credential.source is CredentialSource.platform
    assert route.state is not None and route.state.credentials == {}


@pytest.mark.asyncio
async def test_org_flag_override_off_means_platform_without_policy(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    await _credential(db_session, org)
    db_session.add(
        OrgFeatureFlagOverride(
            organization_id=org.id, flag_name="org_model_credentials", enabled=False
        )
    )
    await db_session.flush()
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    route = await resolver.resolve(ProviderContext(org.id), "openai")
    assert route.state is None
    assert route.credential.source is CredentialSource.platform


@pytest.mark.isolation
@pytest.mark.asyncio
async def test_one_org_key_is_never_resolved_for_another_org(db_session: AsyncSession) -> None:
    org_a = await _org(db_session, "A")
    org_b = await _org(db_session, "B")
    await _credential(db_session, org_a)
    db_session.add(OrgModelProviderSettings(organization_id=org_b.id, own_keys_only=True))
    await db_session.flush()
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))

    route_a = await resolver.resolve(ProviderContext(org_a.id), "openai")
    assert route_a.credential.source is CredentialSource.organization
    with pytest.raises(ProviderNotConfiguredError):
        await resolver.resolve(ProviderContext(org_b.id), "openai")
    # Org B never reads org A's row, even when asking for its secret by A's credential.
    with pytest.raises(ProviderNotConfiguredError):
        await resolver.load_secret(ProviderContext(org_b.id), route_a.credential)


# --- secrets -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_load_secret_decrypts_the_current_row_version(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _credential(db_session, org)
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    stale = ResolvedCredential(
        provider="openai",
        source=CredentialSource.organization,
        credential_id=row.id,
        version=1,
    )
    payload = CredentialCipher.for_model_credentials().encrypt("sk-rotated-key-BBBB")
    await repo.rotate(
        db_session,
        row,
        label="main",
        encrypted_secret=payload.ciphertext,
        encryption_key_id=payload.key_id,
        encryption_algorithm=payload.algorithm,
        secret_fingerprint=payload.fingerprint,
        secret_last4="BBBB",
        base_url=None,
        actor_user_id=None,
    )

    loaded = await resolver.load_secret(ProviderContext(org.id), stale)

    assert loaded.version == 2
    assert loaded.secret is not None
    assert loaded.secret.get_secret_value() == "sk-rotated-key-BBBB"


@pytest.mark.asyncio
async def test_undecryptable_key_is_a_safe_error(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    org = await _org(db_session)
    row = await _credential(db_session, org)
    other = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k2:{other}"))
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=1
    )
    with pytest.raises(ProviderNotConfiguredError) as caught:
        await resolver.load_secret(ProviderContext(org.id), credential)
    assert caught.value.reason == "credential_unavailable"
    assert caught.value.__cause__ is None
    assert ORG_KEY_A not in caplog.text and KEY not in caplog.text


# --- last use ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_touch_last_used_is_throttled_and_skips_platform(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _credential(db_session, org)
    clock = [1000.0]
    resolver = CredentialResolver(
        session_factory=SessionFactory(db_session), clock=lambda: clock[0]
    )
    ctx = ProviderContext(org.id)
    org_credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=1
    )

    await resolver.touch_last_used(ctx, ResolvedCredential("openai", CredentialSource.platform))
    await resolver.touch_last_used(ctx, org_credential)
    await db_session.refresh(row)
    first = row.last_used_at
    assert first is not None

    clock[0] += 60
    calls: list[object] = []
    original = resolver._repository.touch_last_used

    async def spy(*args: Any, **kwargs: Any) -> bool:
        calls.append(kwargs)
        return await original(*args, **kwargs)

    resolver._repository.touch_last_used = spy  # type: ignore[method-assign]
    await resolver.touch_last_used(ctx, org_credential)
    assert calls == []
    clock[0] += 3600
    await resolver.touch_last_used(ctx, org_credential)
    assert len(calls) == 1


def test_touch_throttle_map_forgets_keys_older_than_the_interval() -> None:
    clock = [0.0]
    resolver = CredentialResolver(clock=lambda: clock[0])
    old_key, recent_key = uuid4(), uuid4()
    resolver._last_touched = {old_key: 0.0, recent_key: 3000.0}
    clock[0] = 3600.0
    resolver._prune_last_touched(clock[0])
    assert resolver._last_touched == {recent_key: 3000.0}


@pytest.mark.asyncio
async def test_touch_last_used_failure_is_swallowed(caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        def __call__(self) -> Broken:
            return self

        async def __aenter__(self) -> AsyncSession:
            raise RuntimeError("database down")

        async def __aexit__(self, *exc: object) -> None:
            return None

    resolver = CredentialResolver(session_factory=Broken())
    credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=uuid4(), version=1
    )
    await resolver.touch_last_used(ProviderContext(uuid4()), credential)


# --- auth failure --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mark_invalid_records_event_and_alerts_owners_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    org = await _org(db_session)
    owner = User(
        external_auth_id=f"ext-{uuid4().hex}",
        email=f"owner-{uuid4().hex[:6]}@example.com",
        display_name="Olive Owner",
    )
    admin = User(external_auth_id=f"ext-{uuid4().hex}", email=f"admin-{uuid4().hex[:6]}@ex.com")
    db_session.add_all([owner, admin])
    await db_session.flush()
    db_session.add_all(
        [
            OrganizationMember(organization_id=org.id, user_id=owner.id, role="owner"),
            OrganizationMember(organization_id=org.id, user_id=admin.id, role="admin"),
        ]
    )
    row = await _credential(db_session, org)
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.workers.email_tasks.dispatch_email", lambda **kwargs: sent.append(kwargs)
    )
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=1
    )

    assert await resolver.mark_invalid(ProviderContext(org.id), credential) is True
    assert await resolver.mark_invalid(ProviderContext(org.id), credential) is False

    await db_session.refresh(row)
    assert (row.status, row.last_error_code) == ("invalid", "auth_failed")
    events = (
        (
            await db_session.execute(
                select(OrgProviderCredentialEvent).where(
                    OrgProviderCredentialEvent.credential_id == row.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert [event.event_type for event in events] == ["marked_invalid"]
    assert [mail["recipient_email"] for mail in sent] == [owner.email]
    mail = sent[0]
    assert mail["event_type"] == "security_alert"
    assert "OpenAI" in mail["subject"]
    rendered = str(mail)
    assert ORG_KEY_A not in rendered and ORG_KEY_A[-4:] not in rendered
    assert mail["template_context"]["action_url"].endswith("/admin/model-keys")
    assert ORG_KEY_A not in caplog.text
    # The next resolution refuses rather than moving to the platform key.
    with pytest.raises(ProviderNotConfiguredError):
        await resolver.resolve(ProviderContext(org.id), "openai")


@pytest.mark.asyncio
async def test_mark_invalid_ignores_a_rotated_key(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _credential(db_session, org)
    resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    old_version = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=0
    )
    assert await resolver.mark_invalid(ProviderContext(org.id), old_version) is False
    await db_session.refresh(row)
    assert row.status == "active"


def test_alert_names_unknown_providers_plainly(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.workers.email_tasks.dispatch_email", lambda **kwargs: sent.append(kwargs)
    )
    credential_alerts.send_key_rejected_alerts(uuid4(), "other", [(uuid4(), "o@example.com", None)])
    assert "other" in sent[0]["subject"]


def test_default_session_factory_is_the_application_session() -> None:
    from app.db.session import SessionLocal
    from app.domains.ai.providers.credential_resolver import _default_session_factory

    assert _default_session_factory() is SessionLocal


@pytest.mark.asyncio
async def test_credential_policy_and_governance_writes_invalidate_the_org_state(
    db_session: AsyncSession,
) -> None:
    """Rotate, revoke, own_keys_only, and governance changes bump the organization's cache
    version on commit, so cached resolution state and clients stop using the old key."""
    from app.core.cache_invalidation import (
        has_pending_org_invalidation,
        install_cache_invalidation_listeners,
    )

    install_cache_invalidation_listeners()
    org = await _org(db_session)
    await db_session.commit()
    row = await _credential(db_session, org)
    assert has_pending_org_invalidation(db_session, org.id)
    await db_session.commit()
    await repo.revoke(db_session, row, actor_user_id=None)
    assert has_pending_org_invalidation(db_session, org.id)
    await db_session.commit()
    db_session.add(OrgModelProviderSettings(organization_id=org.id, own_keys_only=True))
    await db_session.flush()
    assert has_pending_org_invalidation(db_session, org.id)
    await db_session.commit()
    db_session.add(OrganizationGovernancePolicy(organization_id=org.id, local_only_mode=True))
    await db_session.flush()
    assert has_pending_org_invalidation(db_session, org.id)


@pytest.mark.isolation
@pytest.mark.asyncio
async def test_end_to_end_org_a_client_carries_only_org_a_key(db_session: AsyncSession) -> None:
    """Real resolver, real SDK clients (no request is sent): the client a call under org A's
    tenant gets is built from org A's key, and org B never gets a client for it."""
    from app.db.tenant_context import tenant_context_scope
    from app.domains.ai.providers.factory import ProviderFactory
    from app.domains.ai.providers.resilience import unwrap

    org_a = await _org(db_session, "A")
    org_b = await _org(db_session, "B")
    await _credential(db_session, org_a, secret=ORG_KEY_A)
    await _credential(db_session, org_b, secret="sk-org-b-0000000000000000BBBB")
    await db_session.flush()
    factory = ProviderFactory()
    factory.resolver = CredentialResolver(session_factory=SessionFactory(db_session))
    routed = unwrap(factory.get_chat_provider("openai"))

    with tenant_context_scope(org_a.id):
        prepared_a = await routed.prepare_call(_chat_request())
    with tenant_context_scope(org_b.id):
        prepared_b = await routed.prepare_call(_chat_request())

    assert prepared_a.target._client.api_key == ORG_KEY_A
    assert prepared_b.target._client.api_key == "sk-org-b-0000000000000000BBBB"
    assert prepared_a.breaker_scope == str(org_a.id) != prepared_b.breaker_scope
    assert ORG_KEY_A not in repr(prepared_a)


def _chat_request() -> Any:
    from app.domains.ai.providers.protocols import ChatCompletionRequest

    return ChatCompletionRequest(prompt="q", model="gpt-x", json_mode=False)
