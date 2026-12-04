"""``/model-credentials`` (1.1.0, R11-09): owner-only key API over HTTP.

Success paths (set, rotate, unchanged, verify, revoke, history, policy), validation, every
non-owner role and API keys refused, organization isolation, re-authentication, redaction
(responses, audit rows, logs, OpenAPI), base URL allowlist and SSRF, and the flag-off 404.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
import structlog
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
from app.core.config import settings
from app.domains.model_provider.services import credential_verifier
from app.domains.model_provider.services.credential_verifier import VerificationResult
from app.main import app
from app.models.enums import OrganizationRole
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.provider_credential import OrgProviderCredential, OrgProviderCredentialEvent
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

URL = f"{API}/model-credentials"
KEY_A = "sk-proj-" + "OrgAKey1" * 5
KEY_B = "sk-proj-" + "OrgBKey2" * 5
ANTHROPIC_KEY = "sk-ant-api03-" + "Anthr0p1c" * 4


class Verifier:
    """Stands in for the provider call; records keys it saw (only in memory)."""

    def __init__(self) -> None:
        self.result = VerificationResult(ok=True)
        self.calls: list[tuple[str, str, str | None]] = []

    async def __call__(self, provider: str, api_key: str, base_url: str | None) -> Any:
        self.calls.append((provider, api_key, base_url))
        return self.result


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    ring = SecretStr(f"k1:{Fernet.generate_key().decode()}")
    monkeypatch.setattr(settings, "model_credential_encryption_keys", ring)
    monkeypatch.setattr(settings, "auth_step_up_mode", "mfa_enrolled")
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", "gateway.example.com")


@pytest.fixture
def verifier(monkeypatch: pytest.MonkeyPatch) -> Verifier:
    fake = Verifier()
    monkeypatch.setattr(credential_verifier, "verify_key", fake)
    return fake


@pytest.fixture
def emails(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.workers.email_tasks.dispatch_email", lambda **kwargs: sent.append(kwargs)
    )
    return sent


class Owner:
    def __init__(self, user: User, access: str) -> None:
        self.user = user
        self.access = access
        # Read now: a rollback inside a request expires the shared session's objects.
        self.org_id: UUID = user.organization_id


async def _member(
    db_session: AsyncSession, role: OrganizationRole = OrganizationRole.owner, org: Any = None
) -> Owner:
    organization = org or await seed_org(db_session)
    user = await seed_member(db_session, organization=organization, role=role)
    access, _ = await seed_session_row(db_session, user, organization.id)
    return Owner(user, access)


async def _reauth(client: AsyncClient, owner: Owner) -> dict[str, str]:
    response = await client.post(
        f"{API}/auth/reauthenticate", headers=bearer(owner.access), json={"password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return bearer(owner.access, **{REAUTH_HEADER: response.json()["reauth_token"]})


async def _put(client: AsyncClient, owner: Owner, provider: str, body: dict[str, Any]) -> Any:
    return await client.put(f"{URL}/{provider}", headers=await _reauth(client, owner), json=body)


async def _rows(db_session: AsyncSession, model: Any, org_id: UUID) -> list[Any]:
    result = await db_session.execute(select(model).where(model.organization_id == org_id))
    return list(result.scalars())


def _code(response: Any) -> str | None:
    detail = response.json().get("detail")
    return detail.get("code") if isinstance(detail, dict) else None


# --- success -------------------------------------------------------------------------------


async def test_owner_sets_rotates_verifies_lists_and_revokes_a_key(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
    emails: list[dict[str, Any]],
) -> None:
    owner = await _member(db_session)
    with structlog.testing.capture_logs() as logs:
        created = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "Prod"})
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["outcome"] == "set"
        assert body["credential"]["last4"] == KEY_A[-4:]
        assert body["credential"]["status"] == "active"
        assert body["credential"]["last_verified_at"] is not None

        same = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "Renamed"})
        assert same.json()["outcome"] == "unchanged"
        assert same.json()["credential"]["label"] == "Renamed"
        assert same.json()["credential"]["version"] == 1

        rotated = await _put(mfa_client, owner, "openai", {"api_key": KEY_B, "label": "Prod"})
        assert rotated.json()["outcome"] == "rotated"
        assert rotated.json()["credential"]["version"] == 2

        listed = await mfa_client.get(URL, headers=bearer(owner.access))
        assert listed.status_code == 200
        assert [item["provider"] for item in listed.json()["items"]] == ["openai"]
        assert listed.json()["own_keys_only"] is False

        verified = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
        assert verified.status_code == 200
        assert verified.json()["verified"] is True
        assert verifier.calls[-1] == ("openai", KEY_B, None)

        history = await mfa_client.get(f"{URL}/events?limit=2", headers=bearer(owner.access))
        assert history.status_code == 200
        assert history.json()["has_more"] is True and len(history.json()["items"]) == 2

        revoked = await mfa_client.delete(f"{URL}/openai", headers=await _reauth(mfa_client, owner))
        assert revoked.status_code == 204
        assert (await mfa_client.get(URL, headers=bearer(owner.access))).json()["items"] == []

    texts = [created.text, same.text, rotated.text, listed.text, verified.text, history.text]
    assert all(key not in text for key in (KEY_A, KEY_B) for text in texts)
    assert all(key not in str(logs) for key in (KEY_A, KEY_B))

    audit = await _rows(db_session, AuditLog, owner.org_id)
    actions = [row.action for row in audit]
    for action in (
        "model_credential.set",
        "model_credential.rotated",
        "model_credential.verified",
        "model_credential.revoked",
    ):
        assert action in actions
    assert all(key not in str(row.metadata_json) for key in (KEY_A, KEY_B) for row in audit)
    assert all(KEY_A[-4:] not in str(row.metadata_json) for row in audit)
    set_row = next(row for row in audit if row.action == "model_credential.set")
    assert set_row.metadata_json["provider"] == "openai"
    assert len(set_row.metadata_json["fingerprint_prefix"]) == 8

    events = await _rows(db_session, OrgProviderCredentialEvent, owner.org_id)
    assert sorted(e.event_type for e in events) == sorted(
        ["set", "verified", "rotated", "verified", "revoked"]
    )
    stored = (await _rows(db_session, OrgProviderCredential, owner.org_id))[0]
    assert KEY_B not in stored.encrypted_secret and stored.status == "revoked"
    # One email per owner for set, rotated, and revoked (not for an unchanged key).
    assert [e["subject"] for e in emails] == [
        "An API key was added for OpenAI in your workspace",
        "The OpenAI API key of your workspace was replaced",
        "The OpenAI API key of your workspace was removed",
    ]
    assert all(KEY_B[-4:] not in str(email) for email in emails)


async def test_events_filter_by_provider_and_paginate(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
    emails: list[dict[str, Any]],
) -> None:
    owner = await _member(db_session)
    await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "o"})
    await _put(mfa_client, owner, "anthropic", {"api_key": ANTHROPIC_KEY, "label": "a"})
    only = await mfa_client.get(f"{URL}/events?provider=anthropic", headers=bearer(owner.access))
    assert [item["event_type"] for item in only.json()["items"]] == ["set"]
    page = await mfa_client.get(f"{URL}/events?limit=1&offset=1", headers=bearer(owner.access))
    body = page.json()
    assert body["offset"] == 1 and body["has_more"] is False and len(body["items"]) == 1


async def test_owner_sets_the_own_keys_only_policy(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    for value in (True, True, False):
        response = await mfa_client.patch(
            f"{URL}/policy", headers=bearer(owner.access), json={"own_keys_only": value}
        )
        assert response.status_code == 200
        assert response.json()["own_keys_only"] is value
    rows = await _rows(db_session, OrgModelProviderSettings, owner.org_id)
    assert rows[0].own_keys_only is False and rows[0].version == 2
    audit = [r for r in await _rows(db_session, AuditLog, owner.org_id)]
    changes = [r for r in audit if r.action == "model_credential.policy_changed"]
    assert len(changes) == 2


async def test_failed_verification_stores_nothing_and_returns_a_reason(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    verifier.result = VerificationResult(ok=False, reason="invalid_key")
    response = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "x"})
    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "verification_failed",
        "message": "The provider did not accept the key.",
        "reason": "invalid_key",
    }
    assert KEY_A not in response.text
    assert await _rows(db_session, OrgProviderCredential, owner.org_id) == []
    audit = await _rows(db_session, AuditLog, owner.org_id)
    failed = [r for r in audit if r.action == "model_credential.verification_failed"]
    assert failed[0].metadata_json["reason"] == "invalid_key"


async def test_reverify_marks_a_rejected_key_invalid(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    await _put(mfa_client, owner, "gemini", {"api_key": "AIza" + "x" * 35, "label": "g"})
    verifier.result = VerificationResult(ok=False, reason="network")
    network = await mfa_client.post(f"{URL}/gemini/verify", headers=bearer(owner.access))
    assert network.json()["verified"] is False and network.json()["reason"] == "network"
    assert network.json()["credential"]["status"] == "active"
    verifier.result = VerificationResult(ok=False, reason="invalid_key")
    rejected = await mfa_client.post(f"{URL}/gemini/verify", headers=bearer(owner.access))
    assert rejected.json()["credential"]["status"] == "invalid"
    actions = [r.action for r in await _rows(db_session, AuditLog, owner.org_id)]
    assert "model_credential.marked_invalid" in actions


# --- validation and safe errors --------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"api_key": "short", "label": "x"},
        {"api_key": KEY_A + " trailing words", "label": "x"},
        {"api_key": KEY_A, "label": "   "},
        {"api_key": KEY_A},
        {"api_key": KEY_A, "label": "x", "extra": 1},
    ],
)
async def test_invalid_bodies_are_refused_without_echoing_the_key(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
    body: dict[str, Any],
) -> None:
    owner = await _member(db_session)
    response = await _put(mfa_client, owner, "openai", body)
    assert response.status_code == 422
    assert KEY_A not in response.text
    assert verifier.calls == []


async def test_unknown_provider_and_missing_key(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    unknown = await _put(mfa_client, owner, "local", {"api_key": KEY_A, "label": "x"})
    assert unknown.status_code == 422 and KEY_A not in unknown.text
    missing = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
    assert missing.status_code == 404 and _code(missing) == "not_found"
    removed = await mfa_client.delete(f"{URL}/openai", headers=await _reauth(mfa_client, owner))
    assert removed.status_code == 404


@pytest.mark.parametrize(
    "base_url",
    [
        "https://evil.example.org/v1",
        "http://gateway.example.com/v1",
        "https://127.0.0.1/v1",
        "https://user:pw@gateway.example.com/v1",
    ],
)
async def test_base_url_outside_the_allowlist_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
    base_url: str,
) -> None:
    owner = await _member(db_session)
    body = {"api_key": KEY_A, "label": "x", "base_url": base_url}
    response = await _put(mfa_client, owner, "openai", body)
    assert response.status_code == 422
    assert _code(response) == "base_url_not_allowed"
    assert verifier.calls == []


async def test_allowlisted_host_resolving_to_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)

    async def private(host: str, port: int) -> list[str]:
        return ["10.0.0.5"]

    monkeypatch.setattr(egress_guard, "_resolver", private)
    body = {"api_key": KEY_A, "label": "x", "base_url": "https://gateway.example.com/v1"}
    response = await _put(mfa_client, owner, "openai", body)
    assert _code(response) == "base_url_not_allowed"

    async def public(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(egress_guard, "_resolver", public)
    accepted = await _put(mfa_client, owner, "openai", body)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["credential"]["base_url"] == "https://gateway.example.com/v1"
    assert verifier.calls[-1][2] == "https://gateway.example.com/v1"


async def test_missing_key_ring_is_a_safe_503(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    response = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "x"})
    assert response.status_code == 503 and _code(response) == "encryption_unavailable"


async def test_openapi_has_no_key_example() -> None:
    schema = str(app.openapi())
    assert "/api/v1/model-credentials/{provider}" in schema
    assert "<the provider API key>" in schema
    assert "sk-" not in schema.replace("sk-ant-", "")


async def test_openapi_documents_refusal_and_rate_limit_responses() -> None:
    paths = app.openapi()["paths"]
    put = paths["/api/v1/model-credentials/{provider}"]["put"]["responses"]
    verify = paths["/api/v1/model-credentials/{provider}/verify"]["post"]["responses"]
    assert {"403", "429"} <= set(put) and {"403", "429"} <= set(verify)


# --- re-authentication ------------------------------------------------------------------------


async def test_put_and_delete_require_a_fresh_reauthentication(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    refused = await mfa_client.put(
        f"{URL}/openai", headers=bearer(owner.access), json={"api_key": KEY_A, "label": "x"}
    )
    assert refused.status_code == 403 and _code(refused) == "reauth_required"
    deleted = await mfa_client.delete(f"{URL}/openai", headers=bearer(owner.access))
    assert deleted.status_code == 403 and _code(deleted) == "reauth_required"
    assert verifier.calls == []


# --- authorization and isolation ----------------------------------------------------------------


NON_OWNER_ROLES = [
    OrganizationRole.admin,
    OrganizationRole.member,
    OrganizationRole.viewer,
    *[role for role in OrganizationRole if role.value in {"developer", "billing_admin"}],
]


@pytest.mark.parametrize("role", NON_OWNER_ROLES)
async def test_every_non_owner_role_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
    role: OrganizationRole,
) -> None:
    caller = await _member(db_session, role)
    headers = bearer(caller.access)
    calls = [
        mfa_client.get(URL, headers=headers),
        mfa_client.get(f"{URL}/events", headers=headers),
        mfa_client.put(f"{URL}/openai", headers=headers, json={"api_key": KEY_A, "label": "x"}),
        mfa_client.post(f"{URL}/openai/verify", headers=headers),
        mfa_client.delete(f"{URL}/openai", headers=headers),
        mfa_client.patch(f"{URL}/policy", headers=headers, json={"own_keys_only": True}),
    ]
    for call in calls:
        response = await call
        assert response.status_code == 403, response.text
        assert KEY_A not in response.text
    assert verifier.calls == []


async def test_api_keys_are_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await _member(db_session)
    raw = await seed_api_key(db_session, owner.org_id, owner.user, ["documents:read"])
    response = await mfa_client.get(URL, headers=bearer(raw))
    assert response.status_code in {401, 403}


async def test_owners_only_see_and_change_their_own_organization(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    alice = await _member(db_session)
    bob = await _member(db_session)
    await _put(mfa_client, alice, "openai", {"api_key": KEY_A, "label": "alice"})

    assert (await mfa_client.get(URL, headers=bearer(bob.access))).json()["items"] == []
    events = await mfa_client.get(f"{URL}/events", headers=bearer(bob.access))
    assert events.json()["items"] == []
    verify = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(bob.access))
    assert verify.status_code == 404
    delete = await mfa_client.delete(f"{URL}/openai", headers=await _reauth(mfa_client, bob))
    assert delete.status_code == 404
    # A forged organization header does not reach Alice's organization.
    forged = await mfa_client.get(
        URL, headers=bearer(bob.access, **{"X-Organization-ID": str(alice.org_id)})
    )
    assert forged.status_code in {200, 403}
    assert "alice" not in forged.text
    alice_rows = await _rows(db_session, OrgProviderCredential, alice.org_id)
    assert [row.status for row in alice_rows] == ["active"]


# --- feature flag ----------------------------------------------------------------------------


async def test_api_is_404_while_organization_keys_are_off(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    headers = bearer(owner.access)
    for response in (
        await mfa_client.get(URL, headers=headers),
        await mfa_client.get(f"{URL}/events", headers=headers),
        await mfa_client.post(f"{URL}/openai/verify", headers=headers),
        await mfa_client.patch(f"{URL}/policy", headers=headers, json={"own_keys_only": True}),
        await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "x"}),
        await mfa_client.delete(f"{URL}/openai", headers=await _reauth(mfa_client, owner)),
    ):
        assert response.status_code == 404
        assert _code(response) == "not_found"
    assert verifier.calls == []


async def test_org_flag_override_turns_the_api_off(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    from app.domains.admin.services.feature_flag_service import FeatureFlagService

    async def disabled(self: Any, session: Any, *, organization_id: Any, flag_name: str) -> bool:
        return False

    monkeypatch.setattr(FeatureFlagService, "is_enabled", disabled)
    owner = await _member(db_session)
    assert (await mfa_client.get(URL, headers=bearer(owner.access))).status_code == 404


# --- R12-03: hosted rerank key ---------------------------------------------------------------


async def test_owner_sets_a_rerank_key_and_other_roles_and_orgs_cannot(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,
) -> None:
    owner = await _member(db_session)
    other = await _member(db_session)
    member = await _member(db_session, OrganizationRole.member, org=None)
    rerank_key = "rk-" + "Rerank01" * 4

    response = await _put(mfa_client, owner, "rerank", {"api_key": rerank_key, "label": "rr"})
    assert response.status_code == 200, response.text
    assert response.json()["credential"]["provider"] == "rerank"
    assert rerank_key not in response.text
    assert verifier.calls == [("rerank", rerank_key, None)]

    refused = await mfa_client.put(
        f"{URL}/rerank", headers=bearer(member.access), json={"api_key": rerank_key, "label": "x"}
    )
    assert refused.status_code == 403 and rerank_key not in refused.text
    assert (await mfa_client.get(URL, headers=bearer(other.access))).json()["items"] == []
    listed = (await mfa_client.get(URL, headers=bearer(owner.access))).json()["items"]
    assert [(item["provider"], item["status"]) for item in listed] == [("rerank", "active")]
