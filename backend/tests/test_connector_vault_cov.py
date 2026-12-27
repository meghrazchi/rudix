from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.connectors.schemas.credentials import (
    ApiTokenCredentialPayload,
    OAuthCredentialPayload,
    ServiceAccountCredentialPayload,
)
from app.domains.connectors.services import credential_vault as mod
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.domains.connectors.services.credential_vault import (
    ConnectorCredentialError,
    ConnectorCredentialVault,
    CredentialVault,
)
from app.models.enums import ConnectorAuthType, ConnectorCredentialStatus

CIPHER = CredentialCipher(secret="vault-secret", key_id="kv1")


def _credential(payload: Any, auth_type: str, **overrides: Any) -> Any:
    base: dict[str, Any] = {
        "organization_id": "org",
        "connection_id": "conn",
        "encrypted_payload": CIPHER.encrypt(json.dumps(payload)).ciphertext,
        "auth_type": auth_type,
        "metadata_json": {"provider_key": "notion", "extra": "meta"},
        "status": ConnectorCredentialStatus.active.value,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_parse_payload_dispatch_by_auth_type() -> None:
    oauth = mod._parse_payload(
        json.dumps({"auth_type": "oauth2", "access_token": "a", "scopes": [" s ", "s"]}),
        ConnectorAuthType.oauth2.value,
    )
    assert isinstance(oauth, OAuthCredentialPayload) and oauth.scopes == ["s"]
    token = mod._parse_payload(
        json.dumps({"auth_type": "api_token", "api_token": "t"}), ConnectorAuthType.api_token.value
    )
    assert isinstance(token, ApiTokenCredentialPayload)
    service = mod._parse_payload(
        json.dumps({"auth_type": "service_account", "service_account_json": {"k": 1}}),
        ConnectorAuthType.service_account.value,
    )
    assert isinstance(service, ServiceAccountCredentialPayload)
    with pytest.raises(ConnectorCredentialError, match="unsupported"):
        mod._parse_payload("{}", "basic")


def test_payload_scope_and_expiry_helpers() -> None:
    expiry = datetime(2030, 1, 1, tzinfo=UTC)
    oauth = OAuthCredentialPayload(access_token="a", scopes=["x"], expires_at=expiry)
    assert mod._payload_scopes(oauth) == ["x"] and mod._payload_expires_at(oauth) == expiry
    api = ApiTokenCredentialPayload(api_token="t")
    assert mod._payload_scopes(api) == [] and mod._payload_expires_at(api) is None


def test_sync_vault_decrypt_merges_metadata_and_rejects_bad_input() -> None:
    vault = CredentialVault(cipher=CIPHER)
    credential = _credential(
        {"auth_type": "api_token", "api_token": "tok"}, ConnectorAuthType.api_token.value
    )
    decrypted = vault.decrypt(credential)
    assert decrypted["api_token"] == "tok"
    assert decrypted["connection_scope"] == "org:conn"
    assert decrypted["extra"] == "meta" and decrypted["provider_key"] == "notion"

    plain = _credential(
        {"auth_type": "api_token", "api_token": "tok"},
        ConnectorAuthType.api_token.value,
        metadata_json=None,
    )
    assert "extra" not in vault.decrypt(plain)

    with pytest.raises(ConnectorCredentialError, match="no stored payload"):
        vault.decrypt(_credential({}, "api_token", encrypted_payload=""))
    with pytest.raises(ConnectorCredentialError, match="decryption failed"):
        vault.decrypt(_credential({}, "api_token", encrypted_payload="not-valid-ciphertext"))
    other = CredentialVault(cipher=CredentialCipher(secret="different", key_id="kv1"))
    with pytest.raises(ConnectorCredentialError, match="decryption failed"):
        other.decrypt(credential)


class _Repo:
    def __init__(self, credential: Any) -> None:
        self.credential = credential
        self.marked: dict[str, Any] = {}

    async def get_current_credential(self, session: Any, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.credential

    async def mark_credential_status(self, session: Any, **kwargs: Any) -> Any:
        self.marked = kwargs
        return kwargs["credential"]


@pytest.mark.asyncio
async def test_load_current_rejects_missing_revoked_and_error_credentials() -> None:
    org, conn = uuid4(), uuid4()
    missing = ConnectorCredentialVault(repository=_Repo(None), cipher=CIPHER)  # type: ignore[arg-type]
    with pytest.raises(ConnectorCredentialError, match="not configured"):
        await missing.load_current(None, organization_id=org, connection_id=conn)  # type: ignore[arg-type]

    for status, message in (
        (ConnectorCredentialStatus.revoked.value, "revoked"),
        (ConnectorCredentialStatus.error.value, "error state"),
    ):
        repo = _Repo(_credential({}, "oauth2", status=status))
        vault = ConnectorCredentialVault(repository=repo, cipher=CIPHER)  # type: ignore[arg-type]
        with pytest.raises(ConnectorCredentialError, match=message):
            await vault.load_current(None, organization_id=org, connection_id=conn)  # type: ignore[arg-type]
        assert repo.kwargs == {"organization_id": org, "connection_id": conn}


@pytest.mark.asyncio
async def test_load_current_decrypts_and_mark_used_keeps_status() -> None:
    credential = _credential(
        {"auth_type": "oauth2", "access_token": "acc"}, ConnectorAuthType.oauth2.value
    )
    repo = _Repo(credential)
    vault = ConnectorCredentialVault(repository=repo, cipher=CIPHER)  # type: ignore[arg-type]
    loaded, payload = await vault.load_current(None, organization_id=uuid4(), connection_id=uuid4())  # type: ignore[arg-type]
    assert loaded is credential and isinstance(payload, OAuthCredentialPayload)
    assert payload.access_token == "acc"

    used_at = datetime(2026, 1, 1, tzinfo=UTC)
    await vault.mark_used(None, credential=credential, used_at=used_at)  # type: ignore[arg-type]
    assert repo.marked["status"] == ConnectorCredentialStatus.active.value
    assert repo.marked["last_used_at"] == used_at
    await vault.mark_used(None, credential=credential)  # type: ignore[arg-type]
    assert repo.marked["last_used_at"] is not None


def test_safe_auth_config_exposes_no_secret_material() -> None:
    vault = ConnectorCredentialVault(repository=_Repo(None), cipher=CIPHER)  # type: ignore[arg-type]
    expires = datetime(2030, 1, 1, tzinfo=UTC)
    credential = SimpleNamespace(
        auth_type="oauth2",
        metadata_json={"provider_key": "confluence"},
        id=uuid4(),
        status="active",
        version=3,
        secret_fingerprint="fp123",
        encryption_key_id="kv1",
        encryption_algorithm="fernet",
        scopes_json=["a"],
        expires_at=expires,
        last_refreshed_at=None,
        revoked_at=expires,
        encrypted_payload="CIPHERTEXT",
    )
    config = vault.safe_connection_auth_config(
        SimpleNamespace(external_account_id="acct"),  # type: ignore[arg-type]
        credential,  # type: ignore[arg-type]
    )
    assert config["expires_at"] == expires.isoformat() and config["last_refreshed_at"] is None
    assert config["revoked_at"] == expires.isoformat()
    assert config["credential_fingerprint"] == "fp123" and config["external_account_id"] == "acct"
    assert config["provider_key"] == "confluence" and config["scopes"] == ["a"]
    assert "CIPHERTEXT" not in json.dumps(config)

    credential.metadata_json = None
    credential.scopes_json = None
    credential.expires_at = None
    credential.revoked_at = None
    bare = vault.safe_connection_auth_config(
        SimpleNamespace(external_account_id=None),  # type: ignore[arg-type]
        credential,  # type: ignore[arg-type]
    )
    assert bare["provider_key"] is None and bare["scopes"] == [] and bare["expires_at"] is None
