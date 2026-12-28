"""The bundled SeaweedFS (ADR 0002): compose services, start and setup scripts, rollout."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.test_deploy_rollout_files import _check_env

_REPO = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO / "infra" / "seaweedfs"
_NAMES = {"common.sh", "start.sh", "init.sh", "healthcheck.sh"}
_COMPOSE = {
    "local": _REPO / "docker-compose.yml",
    "integration": _REPO / "deploy" / "compose" / "docker-compose.integration.yml",
    "staging": _REPO / "deploy" / "compose" / "docker-compose.staging.yml",
    "production": _REPO / "deploy" / "compose" / "docker-compose.production.yml",
}
_PINNED = re.compile(r"\$\{SEAWEEDFS_IMAGE:-chrislusf/seaweedfs:\d+\.\d+@sha256:[0-9a-f]{64}\}")


def _services(name: str) -> dict[str, Any]:
    services: dict[str, Any] = yaml.safe_load(_COMPOSE[name].read_text())["services"]
    return services


# --- compose ------------------------------------------------------------------------------


def test_every_file_runs_the_same_pinned_image() -> None:
    images = {
        _services(name)[service]["image"]
        for name in _COMPOSE
        for service in ("seaweedfs", "seaweedfs-init")
    }
    assert len(images) == 1 and _PINNED.fullmatch(images.pop())


@pytest.mark.parametrize("name", list(_COMPOSE))
def test_containers_are_hardened(name: str) -> None:
    services = _services(name)
    for service in (services["seaweedfs"], services["seaweedfs-init"]):
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert "env_file" not in service
        assert any(str(volume).endswith(":/opt/rudix:ro") for volume in service["volumes"])
    storage = services["seaweedfs"]
    assert storage["user"] == "1000:1000"
    assert storage["stop_grace_period"] == "60s"
    # The credentials file lives in memory, readable by the server's user only.
    assert "/run/seaweedfs:uid=1000,gid=1000,mode=0700" in storage["tmpfs"]
    if name == "local":
        assert storage["ports"] == ["127.0.0.1:9000:8333"]
    else:
        assert "ports" not in storage


@pytest.mark.parametrize("name", ["staging", "production"])
def test_deployments_have_no_default_credentials(name: str) -> None:
    services = _services(name)
    for service in ("seaweedfs", "seaweedfs-init", "minio"):
        environment = services[service]["environment"]
        assert "minioadmin" not in json.dumps(environment)
        assert "SEAWEEDFS_ALLOW_DEFAULT_CREDENTIALS" not in environment
    runner = services["backup-runner"]["environment"]
    assert runner["MINIO_ACCESS_KEY"] == (
        "${OBJECT_STORAGE_READONLY_ACCESS_KEY:-${MINIO_ACCESS_KEY:-}}"
    )


@pytest.mark.parametrize("name", ["local", "staging", "production"])
def test_old_minio_files_are_kept_and_checked(name: str) -> None:
    services = _services(name)
    assert services["minio"]["profiles"] == ["minio"]
    assert services["minio"]["volumes"] == ["minio_data:/data"]
    assert "minio_data:/legacy:ro" in services["seaweedfs-init"]["volumes"]
    # The application waits for the check, so it never starts on an empty store unnoticed.
    condition = services["api"]["depends_on"]["seaweedfs-init"]["condition"]
    assert condition == "service_completed_successfully"
    endpoint = "${OBJECT_STORAGE_ENDPOINT:-http://seaweedfs:8333}"
    for service in services.values():
        environment = service.get("environment") or {}
        assert environment.get("MINIO_ENDPOINT", endpoint) == endpoint


def test_rollouts_ship_every_script() -> None:
    assert {path.name for path in _SCRIPTS.iterdir()} == _NAMES
    terraform = (_REPO / "deploy" / "terraform" / "main.tf").read_text()
    remote = (_REPO / "deploy" / "scripts" / "deploy_compose_remote.sh").read_text()
    listed = terraform.split("seaweedfs_files      = [")[1].split("]")[0]
    assert set(re.findall(r'"([^"]+)"', listed)) == _NAMES
    assert 'filesha256("${local.seaweedfs_config_dir}/${name}")' in terraform
    assert 'destination = "${var.app_path}/seaweedfs"' in terraform
    shipped = remote.split("for seaweedfs_file in ")[1].split(";")[0]
    assert set(shipped.split()) == _NAMES
    assert "$DEPLOY_APP_PATH/seaweedfs/" in remote


def test_deploy_check_covers_storage_images_and_default_secrets() -> None:
    base = "\n".join(
        [
            "REDIS_PASSWORD=abc",
            "QDRANT_IMAGE=qdrant/qdrant:v1.12.0",
            "RABBITMQ_IMAGE=rabbitmq:3.13-management",
            "CADDY_IMAGE=caddy:2.10.2",
            "AUTH_MFA_ENCRYPTION_KEY=mfa-key",
            "MINIO_ROOT_USER=minioadmin",
        ]
    )
    code, output = _check_env(base)
    assert code == 0, output
    for line, expected in (
        ("SEAWEEDFS_IMAGE=chrislusf/seaweedfs:latest", "SEAWEEDFS_IMAGE uses :latest"),
        ("COMPOSE_PROFILES=minio", "MINIO_IMAGE is not set"),
        ("MINIO_ROOT_PASSWORD=minioadmin", "MINIO_ROOT_PASSWORD is the development default"),
        ("MINIO_SECRET_KEY=minioadmin", "MINIO_SECRET_KEY is the development default"),
    ):
        code, output = _check_env(f"{base}\n{line}")
        assert code == 1 and expected in output


# --- scripts ------------------------------------------------------------------------------

_CREDENTIALS = {
    "MINIO_BUCKET": "documents",
    "MINIO_ROOT_USER": "admin",
    "MINIO_ROOT_PASSWORD": "admin-password",
}


def _run(script: str, tmp_path: Path, env: dict[str, str], *, curl: str = "") -> tuple[int, str]:
    """Run a script with stand-ins for curl and weed; the server itself does not exist here."""
    tools = tmp_path / "bin"
    tools.mkdir(exist_ok=True)
    default_curl = "echo '\"DataCenters\": ['"
    commands = {"curl": curl or default_curl, "weed": "echo '\"fsync\": true'"}
    for name, body in commands.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)
    result = subprocess.run(
        ["sh", str(_SCRIPTS / script)],
        env={
            "PATH": f"{tools}:{os.environ['PATH']}",
            "SEAWEEDFS_S3_CONFIG_FILE": str(tmp_path / "s3.json"),
            "LEGACY_MINIO_DIR": str(tmp_path / "legacy"),
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def test_start_writes_limited_identities(tmp_path: Path) -> None:
    secret = 'quo"te back\\slash $x'
    _run(
        "start.sh",
        tmp_path,
        {
            **_CREDENTIALS,
            "MINIO_ROOT_PASSWORD": secret,
            "MINIO_ACCESS_KEY": "app",
            "MINIO_SECRET_KEY": "app-secret",
            "DOCPROC_S3_ACCESS_KEY": "docproc",
            "DOCPROC_S3_SECRET_KEY": "docproc-secret",
            "OBJECT_STORAGE_READONLY_ACCESS_KEY": "reader",
            "OBJECT_STORAGE_READONLY_SECRET_KEY": "reader-secret",
        },
    )
    config = tmp_path / "s3.json"
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    identities = {i["name"]: i for i in json.loads(config.read_text())["identities"]}
    assert identities["administrator"]["credentials"] == [
        {"accessKey": "admin", "secretKey": secret}
    ]
    write = ["Read:documents", "Write:documents", "List:documents", "Tagging:documents"]
    assert {name: identity["actions"] for name, identity in identities.items()} == {
        "administrator": ["Admin"],
        "application": write,
        "docproc": write,
        "readonly": ["Read:documents", "List:documents"],
    }


def test_shared_keys_make_one_identity(tmp_path: Path) -> None:
    shared = {"MINIO_ACCESS_KEY": "app", "MINIO_SECRET_KEY": "app-secret"}
    docproc = {"DOCPROC_S3_ACCESS_KEY": "app", "DOCPROC_S3_SECRET_KEY": "app-secret"}
    _run("start.sh", tmp_path, {**_CREDENTIALS, **shared, **docproc})
    names = [i["name"] for i in json.loads((tmp_path / "s3.json").read_text())["identities"]]
    assert names == ["administrator", "application"]
    root = {"MINIO_ACCESS_KEY": "admin", "MINIO_SECRET_KEY": "admin-password"}
    _run("start.sh", tmp_path, {**_CREDENTIALS, **root})
    names = [i["name"] for i in json.loads((tmp_path / "s3.json").read_text())["identities"]]
    assert names == ["administrator"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"MINIO_BUCKET": ""}, "MINIO_BUCKET is not set"),
        ({"MINIO_ROOT_USER": ""}, "administrator access key is empty"),
        ({"MINIO_ROOT_PASSWORD": ""}, "administrator secret key is empty"),
        ({"MINIO_ROOT_PASSWORD": "short"}, "shorter than 8"),
        ({"MINIO_ROOT_PASSWORD": "minioadmin"}, "development default"),
        ({"MINIO_ROOT_USER": 'a"b'}, "unsupported characters"),
        ({"MINIO_ROOT_PASSWORD": "line\nbreak-secret"}, "unsupported characters"),
        ({"MINIO_ACCESS_KEY": "app"}, "application secret key is empty"),
        ({"MINIO_ACCESS_KEY": "admin", "MINIO_SECRET_KEY": "other"}, "secret keys differ"),
        (
            {
                "OBJECT_STORAGE_READONLY_ACCESS_KEY": "admin",
                "OBJECT_STORAGE_READONLY_SECRET_KEY": "other-secret",
            },
            "already used",
        ),
    ],
)
def test_start_refuses_unsafe_credentials(
    tmp_path: Path, change: dict[str, str], message: str
) -> None:
    """Without identities SeaweedFS would serve everyone, so nothing may start."""
    code, output = _run("start.sh", tmp_path, {**_CREDENTIALS, **change})
    assert code == 1 and message in output
    assert not (tmp_path / "s3.json").exists()
    assert "other-secret" not in output


def test_the_development_default_needs_an_explicit_switch(tmp_path: Path) -> None:
    env = {**_CREDENTIALS, "MINIO_ROOT_PASSWORD": "minioadmin"}
    _run("start.sh", tmp_path, {**env, "SEAWEEDFS_ALLOW_DEFAULT_CREDENTIALS": "true"})
    assert (tmp_path / "s3.json").exists()


_NEW_BUCKET = """case "$*" in
  *--head*) printf 404 ;;
  *versioning=*) printf 200; echo versioned >> "$CURL_LOG" ;;
  *-X*) printf 200; echo created >> "$CURL_LOG" ;;
  *) printf 403 ;;
esac"""


def test_setup_creates_a_private_bucket(tmp_path: Path) -> None:
    log = tmp_path / "log"
    env = {**_CREDENTIALS, "CURL_LOG": str(log)}
    code, output = _run("init.sh", tmp_path, env, curl=_NEW_BUCKET)
    assert code == 0 and "unsigned requests are refused" in output
    assert log.read_text().split() == ["created"]
    env["MINIO_BUCKET_VERSIONING"] = "true"
    assert _run("init.sh", tmp_path, env, curl=_NEW_BUCKET)[0] == 0
    assert log.read_text().split() == ["created", "created", "versioned"]


def test_setup_fails_when_the_store_is_open_or_broken(tmp_path: Path) -> None:
    code, output = _run("init.sh", tmp_path, _CREDENTIALS, curl="printf 200")
    assert code == 1 and "instead of 403" in output
    code, output = _run("init.sh", tmp_path, _CREDENTIALS, curl="printf 500")
    assert code == 1 and "HTTP 500" in output


def test_setup_stops_while_minio_files_are_not_copied(tmp_path: Path) -> None:
    env = {**_CREDENTIALS, "CURL_LOG": str(tmp_path / "log")}
    (tmp_path / "legacy" / "documents").mkdir(parents=True)
    assert _run("init.sh", tmp_path, env, curl=_NEW_BUCKET)[0] == 0  # empty: a new installation
    (tmp_path / "legacy" / "documents" / "uploads").mkdir()
    code, output = _run("init.sh", tmp_path, env, curl=_NEW_BUCKET)
    assert code == 1 and "MINIO_TO_SEAWEEDFS.md" in output
    assert (tmp_path / "legacy" / "documents" / "uploads").is_dir()
    confirmed = {**env, "MINIO_DATA_MIGRATED": "true"}
    assert _run("init.sh", tmp_path, confirmed, curl=_NEW_BUCKET)[0] == 0


def test_other_storage_leaves_the_bundled_one_idle(tmp_path: Path) -> None:
    (tmp_path / "legacy" / "documents" / "uploads").mkdir(parents=True)
    env = {"OBJECT_STORAGE_ENDPOINT": "http://minio:9000"}
    code, output = _run("init.sh", tmp_path, env, curl="exit 1")
    assert code == 0 and "nothing to set up" in output
    assert _run("healthcheck.sh", tmp_path, env, curl="exit 1")[0] == 0
    bundled = {"OBJECT_STORAGE_ENDPOINT": "http://seaweedfs:8333/"}
    assert _run("healthcheck.sh", tmp_path, bundled, curl="exit 1")[0] != 0
    assert _run("healthcheck.sh", tmp_path, bundled)[0] == 0
    no_volumes = "echo '\"DataCenters\": null'"
    assert _run("healthcheck.sh", tmp_path, {}, curl=no_volumes)[0] != 0
