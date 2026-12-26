"""Credential cipher key ring, rotation, settings validation, and script (R11-01)."""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr, ValidationError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from test_config import valid_settings_kwargs

from app.core.config import Environment, Settings, settings
from app.domains.connectors.services import credential_crypto
from app.shared.crypto import credential_cipher
from app.shared.crypto.credential_cipher import (
    CredentialCipher,
    CredentialEncryptionError,
    CredentialKeyUnavailableError,
)
from app.shared.crypto.key_ring import parse_key_ring
from app.shared.crypto.rotation import RotationCounts, rotate_rows

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "rotate_model_credentials.py"
K1 = Fernet.generate_key().decode()
K2 = Fernet.generate_key().decode()
_STAGING = {
    "environment": Environment.staging,
    "api_base_url": "https://api-staging.getrudix.com",
    "frontend_base_url": "https://staging.getrudix.com",
    "cors_origins": "https://staging.getrudix.com",
    "malware_scan_clamav_host": "clamav",
}


def test_reexport_keeps_old_import_path() -> None:
    assert credential_crypto.CredentialCipher is CredentialCipher
    assert credential_crypto.CredentialKeyUnavailableError is CredentialKeyUnavailableError


def test_round_trip_returns_four_part_payload() -> None:
    cipher = CredentialCipher.from_key_ring([("k2", K2), ("k1", K1)])
    ciphertext, key_id, algorithm, fingerprint = cipher.encrypt("sk-secret")
    assert key_id == "k2" and algorithm == "fernet-sha256-v1"
    assert "sk-secret" not in ciphertext and "sk-secret" not in fingerprint
    assert cipher.decrypt(ciphertext, key_id=key_id) == "sk-secret"
    assert cipher.key_ids == ("k2", "k1")


def test_decrypts_with_older_key() -> None:
    old = CredentialCipher.from_key_ring([("k1", K1)]).encrypt("sk-old")
    ring = CredentialCipher.from_key_ring([("k2", K2), ("k1", K1)])
    assert ring.decrypt(old.ciphertext, key_id="k1") == "sk-old"
    assert ring.decrypt(old.ciphertext, key_id="k1") == "sk-old"


def test_missing_key_raises_typed_error_without_leaking() -> None:
    old = CredentialCipher.from_key_ring([("k1", K1)]).encrypt("sk-old")
    ring = CredentialCipher.from_key_ring([("k2", K2)])
    with pytest.raises(CredentialKeyUnavailableError) as caught:
        ring.decrypt(old.ciphertext, key_id="k1")
    assert caught.value.key_id == "k1"
    assert "sk-old" not in str(caught.value) and K1 not in str(caught.value)


def test_wrong_key_for_ciphertext_is_a_safe_error() -> None:
    ring = CredentialCipher.from_key_ring([("k1", K1), ("k2", K2)])
    payload = ring.encrypt("sk-x")
    with pytest.raises(CredentialEncryptionError):
        ring.decrypt(payload.ciphertext, key_id="k2")


def test_default_decrypt_uses_active_key() -> None:
    cipher = CredentialCipher.from_key_ring([("k1", K1)])
    assert cipher.decrypt(cipher.encrypt("v").ciphertext) == "v"


def test_ring_rejects_empty_and_duplicates() -> None:
    with pytest.raises(CredentialEncryptionError):
        CredentialCipher.from_key_ring([])
    with pytest.raises(CredentialEncryptionError):
        CredentialCipher.from_key_ring([("a", K1), ("a", K2)])


def test_parse_key_ring() -> None:
    assert parse_key_ring(None) == []
    assert parse_key_ring(" , ") == []
    assert parse_key_ring(f"a:{K1}, b:{K2}") == [("a", K1), ("b", K2)]
    for bad in ("nocolon", ":key", "a:", f"a:{K1},a:{K2}"):
        with pytest.raises(ValueError):
            parse_key_ring(bad)


def test_for_model_credentials_uses_ring_and_never_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    with pytest.raises(CredentialKeyUnavailableError):
        CredentialCipher.for_model_credentials()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"a:{K1}"))
    assert CredentialCipher.for_model_credentials().key_id == "a"
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr("broken"))
    with pytest.raises(CredentialEncryptionError):
        CredentialCipher.for_model_credentials()


def _row(cipher: CredentialCipher, value: str) -> Any:
    payload = cipher.encrypt(value)
    return SimpleNamespace(
        id=value,
        encrypted_secret=payload.ciphertext,
        encryption_key_id=payload.key_id,
        encryption_algorithm=payload.algorithm,
        secret_fingerprint=payload.fingerprint,
    )


def test_rotate_rows_is_idempotent() -> None:
    old = CredentialCipher.from_key_ring([("k1", K1)])
    ring = CredentialCipher.from_key_ring([("k2", K2), ("k1", K1)])
    rows = [_row(old, "a"), _row(old, "b"), _row(ring, "c")]
    assert rotate_rows(rows, ring) == RotationCounts(rotated=2, skipped=1, failed=0)
    assert {r.encryption_key_id for r in rows} == {"k2"}
    assert ring.decrypt(rows[0].encrypted_secret, key_id="k2") == "a"
    assert rows[0].secret_fingerprint == ring.fingerprint("a")
    assert rotate_rows(rows, ring) == RotationCounts(rotated=0, skipped=3, failed=0)


def test_rotate_rows_counts_failures_without_changing_row() -> None:
    lost = CredentialCipher.from_key_ring([("k0", K1)])
    ring = CredentialCipher.from_key_ring([("k2", K2)])
    row = _row(lost, "z")
    before = row.encrypted_secret
    assert rotate_rows([row], ring).failed == 1
    assert row.encrypted_secret == before


def test_counts_add() -> None:
    total = RotationCounts(1, 2, 3)
    total.add(RotationCounts(1, 1, 1))
    assert total == RotationCounts(2, 3, 4)


def _settings(**extra: Any) -> Settings:
    return Settings(_env_file=None, **valid_settings_kwargs(), **extra)  # type: ignore[arg-type]


def test_settings_accept_and_default() -> None:
    assert _settings().model_credential_encryption_keys is None
    loaded = _settings(model_credential_encryption_keys=f"a:{K1},b:{K2}")
    assert loaded.model_credential_encryption_keys is not None


def test_settings_reject_malformed_ring_without_echoing_keys() -> None:
    with pytest.raises(ValidationError) as caught:
        _settings(model_credential_encryption_keys=f"a:{K1},a:{K2}")
    assert K1 not in str(caught.value)


def test_staging_rejects_ring_reusing_auth_secret() -> None:
    kwargs = valid_settings_kwargs()
    secret = kwargs["app_auth_secret"]
    secret = secret.get_secret_value() if hasattr(secret, "get_secret_value") else secret
    with pytest.raises(ValidationError, match="must not reuse"):
        Settings(
            _env_file=None,
            **{**kwargs, **_STAGING, "model_credential_encryption_keys": f"a:{secret}"},
        )  # type: ignore[arg-type]


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rotate_model_credentials", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Base(DeclarativeBase):
    pass


class _Model(_Base):
    __tablename__ = "fake_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    encryption_key_id: Mapped[str] = mapped_column()


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> list[Any]:
        return self._rows

    def scalar_one(self) -> int:
        return len(self._rows)


class _Session:
    def __init__(self, batches: list[list[Any]]) -> None:
        self.batches = batches
        self.commits = 0
        self.remaining = 0

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def execute(self, query: Any) -> _Result:
        if "count(" in str(query):
            return _Result([object()] * self.remaining)
        return _Result(self.batches.pop(0) if self.batches else [])

    async def commit(self) -> None:
        self.commits += 1


def test_parse_args_defaults() -> None:
    module = _load_script()
    assert module.parse_args([]).batch_size == 100
    assert module.parse_args(["--batch-size", "5"]).batch_size == 5


@pytest.mark.asyncio
async def test_script_rejects_bad_batch_size_and_missing_ring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()
    out: list[str] = []
    assert await module.run(SimpleNamespace(batch_size=0), out=out.append) == 2
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    assert await module.run(SimpleNamespace(batch_size=1), out=out.append) == 2
    assert "empty or invalid" in out[-1]


@pytest.mark.asyncio
async def test_script_reports_unavailable_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_script()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"a:{K1}"))
    monkeypatch.setattr(module, "load_model", lambda: None)
    out: list[str] = []
    assert await module.run(SimpleNamespace(batch_size=1), out=out.append) == 2
    assert "not available" in out[-1]


def test_load_model_missing_module_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_script()
    monkeypatch.setattr(module, "MODEL_PATH", "app.models._missing_provider_credential")
    assert module.load_model() is None


def test_load_model_resolves_real_credential_model() -> None:
    from app.models.provider_credential import OrgProviderCredential

    assert _load_script().load_model() is OrgProviderCredential


def test_load_model_returns_class(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    module = _load_script()
    fake = ModuleType(module.MODEL_PATH)
    fake.OrgProviderCredential = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, module.MODEL_PATH, fake)
    assert module.load_model() is object


@pytest.mark.asyncio
async def test_script_rotates_in_batches_and_reports_counts_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_script()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k2:{K2},k1:{K1}"))
    old = CredentialCipher.from_key_ring([("k1", K1)])
    batches = [[_row(old, "a"), _row(old, "b")], [_row(old, "c")]]
    monkeypatch.setattr(module, "load_model", lambda: _Model)
    session = _Session(batches)
    out: list[str] = []
    code = await module.run(
        SimpleNamespace(batch_size=2), session_factory=lambda: session, out=out.append
    )
    assert code == 0 and session.commits == 2
    assert out[0] == "rotated=3 skipped=0 failed=0 remaining=0"
    assert "can be dropped" in out[1]


@pytest.mark.asyncio
async def test_script_exit_code_one_when_rows_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_script()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k2:{K2}"))
    monkeypatch.setattr(module, "load_model", lambda: _Model)
    lost = CredentialCipher.from_key_ring([("k0", K1)])
    session = _Session([[_row(lost, "a")]])
    out: list[str] = []
    code = await module.run(
        SimpleNamespace(batch_size=5), session_factory=lambda: session, out=out.append
    )
    assert code == 1 and out[0] == "rotated=0 skipped=0 failed=1 remaining=0"
    assert "Keep older" in out[1]


def test_main_runs_script(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_script()

    async def fake_run(args: Any, **_: Any) -> int:
        return 0

    monkeypatch.setattr(module, "run", fake_run)
    assert module.main([]) == 0


@pytest.mark.asyncio
async def test_script_fails_when_rows_remain_on_old_key(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_script()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k2:{K2}"))
    monkeypatch.setattr(module, "load_model", lambda: _Model)
    session = _Session([])
    session.remaining = 2
    out: list[str] = []
    code = await module.run(
        SimpleNamespace(batch_size=5), session_factory=lambda: session, out=out.append
    )
    assert code == 1 and out[0].endswith("remaining=2")


def test_script_defaults_to_maintenance_session() -> None:
    from app.db.session import maintenance_session

    module = _load_script()
    assert module.maintenance_session is maintenance_session
    import inspect

    default = inspect.signature(module.run).parameters["session_factory"].default
    assert default is maintenance_session


def test_fingerprint_with_row_key_id() -> None:
    ring = CredentialCipher.from_key_ring([("k2", K2), ("k1", K1)])
    old = CredentialCipher.from_key_ring([("k1", K1)])
    assert ring.fingerprint("x", key_id="k1") == old.fingerprint("x")
    assert ring.fingerprint("x") != ring.fingerprint("x", key_id="k1")
    with pytest.raises(CredentialKeyUnavailableError):
        ring.fingerprint("x", key_id="zz")


def test_staging_rejects_non_fernet_ring_entry() -> None:
    kwargs = valid_settings_kwargs()
    with pytest.raises(ValidationError, match="valid Fernet"):
        Settings(
            _env_file=None,
            **{**kwargs, **_STAGING, "model_credential_encryption_keys": "a:short-passphrase"},
        )  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="valid Fernet"):
        Settings(
            _env_file=None,
            **{**kwargs, **_STAGING, "model_credential_encryption_keys": "a:pässword"},
        )  # type: ignore[arg-type]
    ok = Settings(
        _env_file=None, **{**kwargs, **_STAGING, "model_credential_encryption_keys": f"a:{K1}"}
    )  # type: ignore[arg-type]
    assert ok.model_credential_encryption_keys is not None


# Written by the connector cipher on main (before 1.1.0); encryption must keep decrypting them.
_LEGACY_CIPHERTEXTS = {
    "legacy-connector-secret": (
        "gAAAAABrEhUflgxhSV2kbF82RpPKi4d5hPvlOOanljX9IdeQn5b7EuBRoPB_GbLY7KdVqSIkg0P9RxDP6x"
        "odRH9f8Uw_VIqazEmWTf6i4VECWJ86rBktcBY="
    ),
    "VGhpcyBpcyBhIDMyLWJ5dGUgRmVybmV0IGtleSEhISE=": (
        "gAAAAABrEhUffURFCYfhZZ37w1o5-X7a6N6qD5J8nYfSi7w6Y9qQjh75cE4SIphwf6dqiNuPsErlJNTlyw"
        "8jlhymE24cTjqEVvWhYFKpcxqu5p7-FfSbWCU="
    ),
}


@pytest.mark.parametrize("secret", sorted(_LEGACY_CIPHERTEXTS))
def test_ciphertexts_written_before_1_1_0_still_decrypt(secret: str) -> None:
    cipher = CredentialCipher(secret=secret, key_id="legacy")
    assert cipher.decrypt(_LEGACY_CIPHERTEXTS[secret]) == '{"password": "hunter2"}'


def test_fingerprint_is_peppered_pbkdf2_not_a_fast_hash() -> None:
    cipher = CredentialCipher.from_key_ring([("k1", K1)])
    pepper = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"rudix-credential-fingerprint-v2"
    ).derive(K1.encode())
    expected = hashlib.pbkdf2_hmac(
        "sha256", b"hunter2", pepper, credential_cipher.FINGERPRINT_ITERATIONS
    ).hex()
    assert credential_cipher.FINGERPRINT_ITERATIONS >= 600_000
    assert cipher.fingerprint("hunter2") == expected
    assert len(expected) == 64 and cipher.encrypt("hunter2").fingerprint == expected
    # Not the pre-1.1.0 HMAC-SHA256 construction, and not reusable across master keys.
    legacy_key = hashlib.sha256(f"connector-credential-fingerprint:{K1}".encode()).digest()
    assert expected != hmac.new(legacy_key, b"hunter2", hashlib.sha256).hexdigest()
    assert CredentialCipher.from_key_ring([("k2", K2)]).fingerprint("hunter2") != expected
