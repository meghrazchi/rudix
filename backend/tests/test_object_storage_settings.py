"""Object storage settings: neutral names, the deprecated MINIO_* names (ADR 0003)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Environment, Settings
from app.core.settings.storage import validate_object_storage

_REPO = Path(__file__).resolve().parents[2]
_VALUES = {
    "ENDPOINT": ("https://new.example.com/", "https://old.example.com/"),
    "ACCESS_KEY": ("new-key", "old-key"),
    "SECRET_KEY": ("new-secret", "old-secret"),
    "BUCKET": ("new-bucket", "old-bucket"),
    "BOOTSTRAP_BUCKET": ("true", "false"),
}


@pytest.fixture(autouse=True)
def _no_storage_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _VALUES:
        monkeypatch.delenv(f"OBJECT_STORAGE_{name}", raising=False)
        monkeypatch.delenv(f"MINIO_{name}", raising=False)


def _load(env_file: Path | None = None) -> Settings:
    return Settings(_env_file=env_file)  # type: ignore[call-arg]


def _storage(settings: Settings) -> dict[str, str]:
    return {
        "ENDPOINT": str(settings.object_storage_endpoint),
        "ACCESS_KEY": settings.object_storage_access_key,
        "SECRET_KEY": settings.object_storage_secret_key.get_secret_value(),
        "BUCKET": settings.object_storage_bucket,
        "BOOTSTRAP_BUCKET": str(settings.object_storage_bootstrap_bucket).lower(),
    }


_NEW = {name: new for name, (new, _) in _VALUES.items()}
_OLD = {name: old for name, (_, old) in _VALUES.items()}


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        (_NEW, {}, _NEW),
        ({}, _OLD, _OLD),
        (_NEW, _OLD, _NEW),
        (dict.fromkeys(_VALUES, ""), _OLD, _OLD),
        (_NEW, dict.fromkeys(_VALUES, ""), _NEW),
        # Setting by setting: the names may be mixed.
        ({"BUCKET": "new-bucket"}, _OLD, {**_OLD, "BUCKET": "new-bucket"}),
    ],
    ids=["new", "old", "both", "empty new", "empty old", "mixed"],
)
@pytest.mark.parametrize("source", ["environment", "file"])
def test_new_name_wins_and_the_old_one_still_counts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    source: str,
    new: dict[str, str],
    old: dict[str, str],
    expected: dict[str, str],
) -> None:
    variables = {f"OBJECT_STORAGE_{name}": value for name, value in new.items()}
    variables |= {f"MINIO_{name}": value for name, value in old.items()}
    env_file = tmp_path / "test.env"
    if source == "environment":
        env_file.write_text("")
        for name, value in variables.items():
            monkeypatch.setenv(name, value)
    else:
        env_file.write_text("".join(f"{name}={value}\n" for name, value in variables.items()))
    assert _storage(_load(env_file)) == expected


def test_compose_overrides_the_old_address_of_an_env_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The container gets OBJECT_STORAGE_ENDPOINT; the env file still names the MinIO host."""
    env_file = tmp_path / "old.env"
    env_file.write_text("MINIO_ENDPOINT=http://minio:9000\n")
    monkeypatch.setenv("MINIO_ENDPOINT", "http://minio:9000")
    monkeypatch.setenv("OBJECT_STORAGE_ENDPOINT", "http://seaweedfs:8333")
    monkeypatch.setenv("MINIO_ACCESS_KEY", "old-key")
    monkeypatch.setenv("MINIO_SECRET_KEY", "old-secret")
    monkeypatch.setenv("MINIO_BUCKET", "old-bucket")
    assert str(_load(env_file).object_storage_endpoint) == "http://seaweedfs:8333/"


def test_credentials_and_bucket_are_required(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError) as error:
        _load()
    missing = {str(item["loc"][0]) for item in error.value.errors()}
    assert {
        "object_storage_access_key",
        "object_storage_secret_key",
        "object_storage_bucket",
    } <= missing


def test_only_development_may_leave_the_address_out(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ACCESS_KEY", "SECRET_KEY", "BUCKET"):
        monkeypatch.setenv(f"OBJECT_STORAGE_{name}", _NEW[name])
    settings = _load()
    assert str(settings.object_storage_endpoint) == "http://localhost:9000/"
    for environment in (Environment.staging, Environment.production):
        deployed = settings.model_copy(update={"environment": environment})
        with pytest.raises(ValueError, match="object_storage_endpoint is required"):
            validate_object_storage(deployed)
    monkeypatch.setenv("MINIO_ENDPOINT", _OLD["ENDPOINT"])
    named = _load().model_copy(update={"environment": Environment.production})
    validate_object_storage(named)


@pytest.mark.parametrize(
    ("env", "code"),
    [
        ({"DEPLOY_OBJECT_STORAGE_BACKUP_PATH": "/backups/files"}, 0),
        ({"DEPLOY_MINIO_BACKUP_PATH": "/backups/files"}, 0),
        (
            {
                "DEPLOY_OBJECT_STORAGE_BACKUP_PATH": "/backups/files",
                "DEPLOY_MINIO_BACKUP_PATH": "/backups/outdated",
            },
            0,
        ),
        (
            {
                "DEPLOY_OBJECT_STORAGE_BACKUP_PATH": "",
                "DEPLOY_MINIO_BACKUP_PATH": "/backups/files",
            },
            0,
        ),
        ({}, 1),
    ],
)
def test_backup_gate_reads_both_names(env: dict[str, str], code: int) -> None:
    result = subprocess.run(
        ["sh", str(_REPO / "deploy" / "scripts" / "check_remote_backups.sh")],
        env={
            "PATH": os.environ["PATH"],
            "DEPLOY_SSH_HOST": "deploy.invalid",
            "DEPLOY_SSH_USER": "deploy",
            "DEPLOY_SSH_PRIVATE_KEY": "placeholder",
            "DEPLOY_POSTGRES_BACKUP_PATH": "/backups/postgres",
            "DEPLOY_QDRANT_BACKUP_PATH": "/backups/qdrant",
            "DEPLOY_BACKUP_CHECK_PRINT_ONLY": "true",
            **env,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == code
    if code == 0:
        assert "p='/backups/files'" in result.stdout and "outdated" not in result.stdout
        assert "for object-storage:" in result.stdout
    else:
        assert "DEPLOY_OBJECT_STORAGE_BACKUP_PATH" in result.stderr
