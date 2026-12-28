"""R17-09 review fixes: passphrase redaction, token order, step-up audit, limits, download."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    bearer,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_portability_api_export_r17_09 import (  # noqa: F401  (fixtures re-export)
    PASS,
    completed_export,
    enabled,
    member,
    reauth,
    storage,
)
from test_portability_api_import_r17_09 import api_on, seeded_import  # noqa: F401

from app.application.portability import cli_ops
from app.auth.recent_auth import REAUTH_HEADER
from app.clients import redis_client as redis_module
from app.core.config import RateLimitRedisFailureMode, settings
from app.core.errors import redact_validation_errors
from app.core.logging import is_sensitive_key
from app.domains.portability.services import archive_storage
from app.models.usage import AuditLog
from app.rate_limit import sliding_window

pytestmark = [pytest.mark.isolation]

BASE = f"{API}/admin/portability"
LONG = "p" * 1100
EXPORT_ACTIONS = ("organization_data.export.requested",)


def test_passphrase_keys_are_sensitive() -> None:
    for key in ("passphrase", "passphrase_confirm", "Passphrase", "new_passphrase"):
        assert is_sensitive_key(key)
    masked = redact_validation_errors(
        [
            {"loc": ("body", "passphrase"), "input": LONG},
            {"loc": ("body",), "input": {"kind": "full", "passphrase": LONG}},
        ]
    )
    assert LONG not in str(masked)


@pytest.mark.asyncio
async def test_422_bodies_never_echo_the_passphrase(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],  # noqa: F811
) -> None:
    owner = await member(db_session)
    job = await seeded_import(db_session, owner)
    headers = bearer(owner.access)
    too_long = await mfa_client.post(
        f"{BASE}/exports", headers=headers, json={"kind": "full", "passphrase": LONG}
    )
    model_level = await mfa_client.post(
        f"{BASE}/exports",
        headers=headers,
        json={"kind": "full", "passphrase": LONG, "from": "2026-02-01", "to": "2026-01-01"},
    )
    validate = await mfa_client.post(
        f"{BASE}/imports/{job.id}/validate", headers=headers, json={"passphrase": LONG}
    )
    apply = await mfa_client.post(
        f"{BASE}/imports/{job.id}/apply", headers=headers, json={"passphrase": LONG, "x": 1}
    )
    for response in (too_long, model_level, validate, apply):
        assert response.status_code == 422
        assert LONG not in response.text


@pytest.mark.parametrize(
    "extra",
    [
        {"passphrase": "short"},
        {"options": {"date_from": "2026-02-01T00:00:00Z", "date_to": "2026-01-01T00:00:00Z"}},
    ],
)
@pytest.mark.asyncio
async def test_invalid_body_does_not_consume_the_reauth_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enabled: list[dict[str, Any]],  # noqa: F811
    extra: dict[str, Any],
) -> None:
    owner = await member(db_session)
    headers = await reauth(mfa_client, owner)
    bad = await mfa_client.post(
        f"{BASE}/exports", headers=headers, json={"kind": "full", "passphrase": PASS, **extra}
    )
    assert bad.status_code == 422
    good = await mfa_client.post(
        f"{BASE}/exports", headers=headers, json={"kind": "full", "passphrase": PASS}
    )
    assert good.status_code == 201, good.text
    assert headers[REAUTH_HEADER]


@pytest.mark.asyncio
async def test_full_export_audit_row_is_marked_step_up(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    enabled: list[dict[str, Any]],  # noqa: F811
) -> None:
    owner = await member(db_session)
    created = await mfa_client.post(
        f"{BASE}/exports",
        headers=await reauth(mfa_client, owner),
        json={"kind": "full", "passphrase": PASS},
    )
    assert created.status_code == 201
    row = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "organization_data.export.requested")
        )
    ).scalar_one()
    assert row.metadata_json["step_up"] is True
    later = await mfa_client.get(f"{BASE}/jobs", headers=bearer(owner.access))
    assert later.status_code == 200
    from app.core.step_up_context import current_step_up_action

    assert current_step_up_action() is None


@pytest.mark.asyncio
async def test_chunk_route_has_its_own_limit(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],  # noqa: F811
) -> None:
    owner = await member(db_session)
    job = await seeded_import(db_session, owner, status="queued", stage="upload")
    seen: list[str] = []

    class Verdict:
        allowed = True
        retry_after_seconds = 1

    async def check(redis: Any, **kwargs: Any) -> Verdict:
        seen.append(f"{kwargs['user_key']}|{kwargs['user_limit']}")
        verdict = Verdict()
        verdict.allowed = "import_chunk" not in str(kwargs["user_key"])
        return verdict

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    monkeypatch.setattr(settings, "rate_limit_portability_chunk_requests", 777)
    monkeypatch.setattr(redis_module, "redis_client", object())
    monkeypatch.setattr(sliding_window, "check", check)
    response = await mfa_client.put(
        f"{BASE}/imports/{job.id}/chunks",
        params={"offset": 0},
        headers=bearer(owner.access),
        content=b"abcd",
    )
    assert response.status_code == 429
    assert any(item.endswith("portability.import_chunk:org|777") for item in seen)
    assert not any("scope" in item and "chunks" in item for item in seen)


@pytest.mark.asyncio
async def test_failed_downloads_write_no_downloaded_row(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    storage: dict[str, Any],  # noqa: F811
) -> None:
    owner = await member(db_session)
    job = await completed_export(db_session, owner)
    url = f"{BASE}/exports/{job.id}/download"
    for error, expected in (
        (archive_storage.ArchiveNotFound(), 404),
        (archive_storage.RangeNotSatisfiable(6), 416),
    ):
        storage["error"] = error
        response = await mfa_client.get(url, headers=bearer(owner.access))
        assert response.status_code == expected
    monkey = pytest.MonkeyPatch()
    monkey.setattr(
        "app.interfaces.http.admin_portability_full.get_object_storage_client", lambda: None
    )
    try:
        assert (await mfa_client.get(url, headers=bearer(owner.access))).status_code == 503
    finally:
        monkey.undo()
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "organization_data.export.downloaded" not in actions
    storage["error"] = None
    ok = await mfa_client.get(url, headers=bearer(owner.access))
    assert ok.status_code == 200
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("organization_data.export.downloaded") == 1


@pytest.mark.asyncio
async def test_cancel_checks_permission_before_loading(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    from uuid import uuid4

    from app.models.enums import OrganizationRole

    admin = await member(db_session, OrganizationRole.admin)
    missing = await mfa_client.post(f"{BASE}/jobs/{uuid4()}/cancel", headers=bearer(admin.access))
    assert missing.status_code == 403


@pytest.mark.asyncio
async def test_partial_cli_file_is_removed_on_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b"abc"
        raise ConnectionError("lost")

    async def fake_open(client: Any, key: str, range_header: Any) -> Any:
        return archive_storage.ArchiveDownload(200, {}, chunks())

    monkeypatch.setattr(archive_storage, "open_download", fake_open)
    output = tmp_path / "partial.rxa"
    with pytest.raises(ConnectionError):
        await cli_ops._write_archive(object(), "k", output)
    assert not output.exists()
    assert os.listdir(tmp_path) == []


@pytest.mark.asyncio
async def test_exempt_principal_gets_no_step_up_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import uuid4

    from starlette.requests import Request

    from app.auth.models import AuthenticatedPrincipal
    from app.domains.admin.schemas.portability import WorkspaceExportRequest
    from app.interfaces.http import portability_access as access

    async def allow(*_: Any, **__: Any) -> Any:
        return None

    monkeypatch.setattr(access, "require_full_export_flag", allow)
    monkeypatch.setattr(access, "enforce_org_action_limit", allow)
    monkeypatch.setattr(access, "verify_recent_auth", allow)
    monkeypatch.setattr(access, "require_owner_permission", lambda _p: allow)
    external = AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=str(uuid4()),
        roles=["owner"],
        auth_provider="clerk",
    )
    payload = WorkspaceExportRequest(kind="full", passphrase=PASS)  # type: ignore[arg-type]
    request = Request({"type": "http", "headers": []})
    marker = await access.guard_full_export(request, external, object(), payload)  # type: ignore[arg-type]
    assert marker is None
