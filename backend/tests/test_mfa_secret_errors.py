"""MFA secret errors answer 503 ``mfa_unavailable`` (1.0.0, B1).

A stored TOTP secret that cannot be decrypted (rotated key id, other key) or a missing
encryption key used to escape as a 500. Every MFA route that touches a secret now answers
503 with a safe message (no key id, no exception text), logs ``auth.mfa.secret_error`` with a
fixed reason, counts ``rudix_auth_mfa_secret_errors_total``, and does not count the attempt
towards the user's lockout.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from httpx import AsyncClient, Response
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    fresh_code,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    require_mfa,
    seed_member,
    seed_org,
    signed_in_enrolled,
    step_up_token,
)
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.step_up import STEP_UP_HEADER
from app.core.config import Environment, settings
from app.core.metrics import registry
from app.domains.auth.services import mfa_secrets
from app.models.user import User

pytestmark = [pytest.mark.asyncio]

ROTATED_KEY_ID = "mfa-rotated-key-id-xyz"


@pytest.fixture(autouse=True)
def _metrics_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)


def _metric(operation: str, reason: str) -> float:
    value = registry.get_sample_value(
        "rudix_auth_mfa_secret_errors_total", {"operation": operation, "reason": reason}
    )
    return float(value or 0.0)


def _detail(response: Response) -> dict[str, Any]:
    body = response.json()
    for candidate in (body.get("detail"), (body.get("error") or {}).get("details")):
        if isinstance(candidate, dict) and "code" in candidate:
            return candidate
    error = body.get("error") or {}
    return {"code": error.get("code"), "message": error.get("message")}


def _assert_unavailable(response: Response) -> None:
    assert response.status_code == 503, response.text
    detail = _detail(response)
    assert detail["code"] == "mfa_unavailable"
    text = response.text
    for leaked in (
        ROTATED_KEY_ID,
        settings.auth_mfa_encryption_key_id,
        "decrypt",
        "key id",
        "Traceback",
    ):
        assert leaked not in text


def _assert_logged(caplog: pytest.LogCaptureFixture, reason: str) -> None:
    lines = [r.getMessage() for r in caplog.records if "auth.mfa.secret_error" in r.getMessage()]
    assert lines, "auth.mfa.secret_error was not logged"
    assert any(reason in line for line in lines)
    assert all(ROTATED_KEY_ID not in line for line in lines)


async def _failed_attempts(db_session: AsyncSession, user: User) -> int:
    await db_session.refresh(user)
    return int(user.failed_login_attempts or 0)


async def test_login_verify_with_a_rotated_key_id_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    challenge = await login(mfa_client, user)
    token = challenge.json()["challenge_token"]
    code = await fresh_code(db_session, user.id, enrolled.secret)
    before = _metric("verify", "key_id_mismatch")

    original_key_id = settings.auth_mfa_encryption_key_id
    monkeypatch.setattr(settings, "auth_mfa_encryption_key_id", ROTATED_KEY_ID)
    response = await mfa_client.post(
        f"{API}/auth/mfa/verify", json={"challenge_token": token, "code": code}
    )

    _assert_unavailable(response)
    assert _metric("verify", "key_id_mismatch") == before + 1
    _assert_logged(caplog, "key_id_mismatch")
    assert await _failed_attempts(db_session, user) == 0
    # The challenge was not consumed: once the key is back, the same challenge works.
    monkeypatch.setattr(settings, "auth_mfa_encryption_key_id", original_key_id)
    retry = await mfa_client.post(
        f"{API}/auth/mfa/verify", json={"challenge_token": token, "code": code}
    )
    assert retry.status_code == 200, retry.text


async def test_login_verify_with_a_recovery_code_and_no_key_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    before = _metric("verify", "key_unavailable")

    def _no_key() -> bytes:
        raise mfa_secrets.MfaSecretError("no key", reason="key_unavailable")

    monkeypatch.setattr(mfa_secrets, "_recovery_key", _no_key)
    response = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={"challenge_token": token, "recovery_code": enrolled.recovery_codes[0]},
    )
    _assert_unavailable(response)
    assert _metric("verify", "key_unavailable") == before + 1
    assert await _failed_attempts(db_session, user) == 0


async def test_step_up_with_another_key_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    code = await fresh_code(db_session, user.id, enrolled.secret)
    before = _metric("verify", "decrypt_failed")

    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("a-different-mfa-key"))
    response = await mfa_client.post(
        f"{API}/auth/mfa/step-up", headers=bearer(enrolled.access_token), json={"code": code}
    )
    _assert_unavailable(response)
    assert _metric("verify", "decrypt_failed") == before + 1
    assert await _failed_attempts(db_session, user) == 0


async def test_enrolment_confirm_with_a_rotated_key_id_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    access = (await login(mfa_client, user)).json()["access_token"]
    started = await mfa_client.post(
        f"{API}/auth/mfa/totp/enroll", headers=bearer(access), json={"password": PASSWORD}
    )
    assert started.status_code == 200, started.text
    code = await fresh_code(db_session, user.id, started.json()["secret"])
    before = _metric("confirm", "key_id_mismatch")

    monkeypatch.setattr(settings, "auth_mfa_encryption_key_id", ROTATED_KEY_ID)
    response = await mfa_client.post(
        f"{API}/auth/mfa/totp/confirm", headers=bearer(access), json={"code": code}
    )
    _assert_unavailable(response)
    assert _metric("confirm", "key_id_mismatch") == before + 1


async def test_login_enrolment_confirm_with_a_rotated_key_id_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    await require_mfa(db_session, org.id)
    token = (await login(mfa_client, user)).json()["challenge_token"]
    started = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/start", json={"challenge_token": token}
    )
    assert started.status_code == 200, started.text
    code = await fresh_code(db_session, user.id, started.json()["secret"])

    monkeypatch.setattr(settings, "auth_mfa_encryption_key_id", ROTATED_KEY_ID)
    response = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/confirm", json={"challenge_token": token, "code": code}
    )
    _assert_unavailable(response)
    assert await _failed_attempts(db_session, user) == 0


async def test_enrolment_start_without_a_key_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    access = (await login(mfa_client, user)).json()["access_token"]
    before = _metric("enrol", "key_unavailable")

    def _no_key(_secret: str) -> object:
        raise mfa_secrets.MfaSecretError("no key", reason="key_unavailable")

    monkeypatch.setattr(mfa_secrets, "encrypt_secret", _no_key)
    response = await mfa_client.post(
        f"{API}/auth/mfa/totp/enroll", headers=bearer(access), json={"password": PASSWORD}
    )
    _assert_unavailable(response)
    assert _metric("enrol", "key_unavailable") == before + 1


async def test_recovery_code_regeneration_without_a_key_is_503(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    step_up = await step_up_token(mfa_client, db_session, enrolled)
    before = _metric("recovery_codes", "key_unavailable")

    def _no_key() -> bytes:
        raise mfa_secrets.MfaSecretError("no key", reason="key_unavailable")

    monkeypatch.setattr(mfa_secrets, "_recovery_key", _no_key)
    response = await mfa_client.post(
        f"{API}/auth/mfa/recovery-codes/regenerate",
        headers=bearer(enrolled.access_token, **{STEP_UP_HEADER: step_up}),
    )
    _assert_unavailable(response)
    assert _metric("recovery_codes", "key_unavailable") == before + 1


# ── Unit: the secret helpers raise MfaSecretError with a fixed reason ─────────────


def test_missing_key_outside_development_is_key_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", None)
    monkeypatch.setattr(settings, "connector_credential_encryption_key", None)
    monkeypatch.setattr(settings, "environment", Environment.production)
    with pytest.raises(mfa_secrets.MfaSecretError) as recovery:
        mfa_secrets.hash_recovery_code("abcde-12345")
    assert recovery.value.reason == "key_unavailable"
    with pytest.raises(mfa_secrets.MfaSecretError) as encrypt:
        mfa_secrets.encrypt_secret("JBSWY3DPEHPK3PXP")
    assert encrypt.value.reason == "key_unavailable"


def test_decrypt_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("first-key"))
    payload = mfa_secrets.encrypt_secret("JBSWY3DPEHPK3PXP")
    with pytest.raises(mfa_secrets.MfaSecretError) as mismatch:
        mfa_secrets.decrypt_secret(payload.ciphertext, key_id="other")
    assert mismatch.value.reason == "key_id_mismatch"
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("second-key"))
    with pytest.raises(mfa_secrets.MfaSecretError) as failed:
        mfa_secrets.decrypt_secret(payload.ciphertext, key_id=payload.key_id)
    assert failed.value.reason == "decrypt_failed"
    assert set(mfa_secrets.MFA_SECRET_REASONS) == {
        "key_id_mismatch",
        "decrypt_failed",
        "key_unavailable",
    }
