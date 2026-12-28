"""R17-09: owner import API (disabled by default, upload, validate, report view, apply)."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    bearer,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_portability_api_export_r17_09 import Owner, code, member

from app.core.config import settings
from app.domains.portability.services.apply.progress import ApplyState
from app.domains.portability.services.import_.schemas import (
    EmbeddingPlan,
    IdentityEntry,
    IdentityPlan,
    ImportPlan,
    ImportValidationReport,
)
from app.interfaces.http import admin_portability_full as full
from app.models.enums import OrganizationRole
from app.models.portability import WorkspacePortabilityJob
from app.models.usage import AuditLog
from tests.portability_import_support import FakeStore

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

BASE = f"{API}/admin/portability/imports"
PASS = "correct horse battery staple"


@pytest.fixture(autouse=True)
def api_on(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.setattr(settings, "org_import_api_enabled", True)
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 4)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 4096)
    store = FakeStore()
    sent: dict[str, Any] = {"validate": [], "apply": [], "store": store, "fail": False}

    def validate(**kw: Any) -> None:
        if sent["fail"]:
            raise ConnectionError("down")
        sent["validate"].append(kw)

    def apply(**kw: Any) -> None:
        if sent["fail"]:
            raise ConnectionError("down")
        sent["apply"].append(kw)

    monkeypatch.setattr(full, "enqueue_import_validation", validate)
    monkeypatch.setattr(full, "enqueue_import_apply", apply)
    monkeypatch.setattr(full, "get_object_storage_client", lambda: store)
    return sent


def hdr(owner: Owner) -> dict[str, str]:
    return bearer(owner.access)


async def start(client: AsyncClient, owner: Owner, size: int) -> str:
    response = await client.post(f"{BASE}/uploads", headers=hdr(owner), json={"total_size": size})
    assert response.status_code == 201, response.text
    return str(response.json()["job_id"])


def sample_report(ok: bool = True) -> dict[str, Any]:
    plan = ImportPlan(
        format_version="2.0",
        source_alembic_head="a",
        target_alembic_head="b",
        id_mode="remap",
        id_collisions={"documents": 3},
        embedding=EmbeddingPlan(decision="none", reason="r"),
        identity=IdentityPlan(
            users_in_archive=2,
            matched=1,
            to_create=1,
            sample=[IdentityEntry(email="secret@y.example", status="matched")],
        ),
    )
    return ImportValidationReport(ok=ok, plan=plan).model_dump(mode="json")


async def seeded_import(db: AsyncSession, owner: Owner, **changes: Any) -> WorkspacePortabilityJob:
    values: dict[str, Any] = {
        "organization_id": owner.org_id,
        "job_type": "import",
        "kind": "full",
        "status": "validated",
        "stage": "planned",
        "plan_json": sample_report(),
        "parameters_json": {},
        "progress_json": {"upload": {"received": 10, "total": 10, "complete": True}},
    }
    values.update(changes)
    job = WorkspacePortabilityJob(**values)
    db.add(job)
    await db.commit()
    return job


async def test_routes_are_hidden_when_the_api_is_off(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    monkeypatch.setattr(settings, "org_import_api_enabled", False)
    for method, path in [
        ("POST", "/uploads"),
        ("GET", f"/{owner.org_id}"),
        ("POST", f"/{owner.org_id}/validate"),
    ]:
        response = await mfa_client.request(method, BASE + path, headers=hdr(owner), json={})
        assert response.status_code == 404


@pytest.mark.parametrize("role", [OrganizationRole.admin, OrganizationRole.member])
async def test_only_owners_may_import(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    role: OrganizationRole,
) -> None:
    caller = await member(db_session, role)
    response = await mfa_client.post(
        f"{BASE}/uploads", headers=hdr(caller), json={"total_size": 10}
    )
    assert response.status_code == 403


async def test_upload_flow_resume_and_finalize(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],
) -> None:
    owner = await member(db_session)
    data = b"0123456789abcdef"
    job_id = await start(mfa_client, owner, len(data))
    first = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=data[:8]
    )
    assert first.status_code == 200 and first.json()["received"] == 8
    skipped = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 12}, headers=hdr(owner), content=data[12:]
    )
    assert skipped.status_code == 409 and code(skipped) == "upload_offset_mismatch"
    assert skipped.json()["detail"]["expected_offset"] == 8
    second = await mfa_client.post(
        f"{BASE}/{job_id}/chunks", params={"offset": 8}, headers=hdr(owner), content=data[8:]
    )
    assert second.json()["received"] == 16
    wrong = await mfa_client.post(
        f"{BASE}/{job_id}/finalize",
        headers=hdr(owner),
        json={"total_size": 16, "sha256": "0" * 64},
    )
    assert wrong.status_code == 422 and code(wrong) == "upload_checksum_mismatch"
    again = await mfa_client.get(f"{BASE}/{job_id}", headers=hdr(owner))
    assert again.json()["upload"]["received"] == 0
    for offset in (0, 8):
        await mfa_client.put(
            f"{BASE}/{job_id}/chunks",
            params={"offset": offset},
            headers=hdr(owner),
            content=data[offset : offset + 8],
        )
    done = await mfa_client.post(
        f"{BASE}/{job_id}/finalize",
        headers=hdr(owner),
        json={"total_size": 16, "sha256": hashlib.sha256(data).hexdigest()},
    )
    assert done.status_code == 200 and done.json()["complete"] is True
    closed = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 16}, headers=hdr(owner), content=b"x"
    )
    assert closed.status_code == 409 and code(closed) == "upload_closed"
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "organization_data.import.upload_started" in actions
    assert "organization_data.import.upload_finalized" in actions


async def test_chunk_and_upload_limits(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    job_id = await start(mfa_client, owner, 100_000)
    big = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=b"x" * 5000
    )
    assert big.status_code == 413 and code(big) == "upload_too_large"

    async def stream() -> Any:
        yield b"y" * 3000
        yield b"y" * 3000

    streamed = await mfa_client.put(
        f"{BASE}/{job_id}/chunks",
        params={"offset": 0},
        headers={**hdr(owner), "Transfer-Encoding": "chunked"},
        content=stream(),
    )
    assert streamed.status_code == 413
    tiny = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=b"ab"
    )
    assert tiny.status_code == 422
    huge = await mfa_client.post(f"{BASE}/uploads", headers=hdr(owner), json={"total_size": 2**49})
    assert huge.status_code == 413
    missing = await mfa_client.put(
        f"{BASE}/{owner.org_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=b"abcd"
    )
    assert missing.status_code == 404


async def test_second_upload_conflicts_and_storage_down(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    job_id = await start(mfa_client, owner, 100)
    blocked = await mfa_client.post(f"{BASE}/uploads", headers=hdr(owner), json={"total_size": 5})
    assert blocked.status_code == 409
    monkeypatch.setattr(full, "get_object_storage_client", lambda: None)
    down = await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=b"abcd"
    )
    assert down.status_code == 503 and code(down) == "storage_unavailable"


async def test_job_running_blocks_a_new_upload(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    await seeded_import(db_session, owner, status="running")
    blocked = await mfa_client.post(f"{BASE}/uploads", headers=hdr(owner), json={"total_size": 5})
    assert blocked.status_code == 409 and code(blocked) == "job_already_running"
    invalid = await mfa_client.post(f"{BASE}/uploads", headers=hdr(owner), json={"total_size": 0})
    assert invalid.status_code == 422


async def test_validate_needs_a_complete_upload_and_never_echoes_passphrase(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],
) -> None:
    owner = await member(db_session)
    open_job = await seeded_import(
        db_session,
        owner,
        status="queued",
        stage="upload",
        plan_json=None,
        progress_json={"upload": {"received": 0, "total": 10, "complete": False}},
    )
    early = await mfa_client.post(
        f"{BASE}/{open_job.id}/validate", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert early.status_code == 409 and code(early) == "import_not_validatable"
    assert PASS not in early.text
    open_job.progress_json = {"upload": {"received": 10, "total": 10, "complete": True}}
    await db_session.commit()
    ok = await mfa_client.post(
        f"{BASE}/{open_job.id}/validate", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert ok.status_code == 202, ok.text
    assert api_on["validate"][0]["passphrase"] == PASS and PASS not in ok.text
    bad = await mfa_client.post(f"{BASE}/{open_job.id}/validate", headers=hdr(owner), json={})
    assert bad.status_code == 422 and PASS not in bad.text
    api_on["fail"] = True
    down = await mfa_client.post(
        f"{BASE}/{open_job.id}/validate", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert down.status_code == 503 and code(down) == "queue_unavailable"
    await db_session.refresh(open_job)
    assert open_job.status == "queued"
    rows = (await db_session.execute(select(AuditLog.metadata_json))).scalars().all()
    assert PASS not in str(rows)


async def test_get_import_returns_the_owner_view_only(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    other = await member(db_session)
    job = await seeded_import(db_session, owner)
    foreign = await seeded_import(db_session, other)
    response = await mfa_client.get(f"{BASE}/{job.id}", headers=hdr(owner))
    assert response.status_code == 200, response.text
    identity = response.json()["report"]["plan"]["identity"]
    assert identity["users_in_archive"] == 2 and identity["sample"] == []
    assert identity["matched"] == 0 and "secret@y.example" not in response.text
    assert response.json()["report"]["plan"]["id_collisions"] == {}
    cross = await mfa_client.get(f"{BASE}/{foreign.id}", headers=hdr(owner))
    assert cross.status_code == 404
    plain = await seeded_import(db_session, owner, plan_json=None, progress_json=None)
    empty = await mfa_client.get(f"{BASE}/{plain.id}", headers=hdr(owner))
    assert empty.json()["report"] is None and empty.json()["upload"] is None


async def test_apply_checks_state_mapping_and_stores_options(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],
) -> None:
    owner = await member(db_session)
    job = await seeded_import(db_session, owner)
    bad_map = await mfa_client.post(
        f"{BASE}/{job.id}/apply",
        headers=hdr(owner),
        json={"passphrase": PASS, "mapping": {"members": {"nope": "x"}}},
    )
    assert bad_map.status_code == 422 and code(bad_map) == "mapping_invalid"
    ok = await mfa_client.post(
        f"{BASE}/{job.id}/apply",
        headers=hdr(owner),
        json={
            "passphrase": PASS,
            "mapping": {"members": {"A@x.io": "b@x.io"}},
            "allow_existing": ["Z@x.io"],
            "send_set_password_emails": True,
        },
    )
    assert ok.status_code == 202, ok.text
    assert api_on["apply"][0]["passphrase"] == PASS
    assert ok.json()["job"]["parameters"]["apply"] == {
        "send_set_password_emails": True,
        "mapped_members": 1,
    }
    assert "a@x.io" not in ok.text
    await db_session.refresh(job)
    stored = job.parameters_json["apply"]
    assert stored["mapping"]["members"] == {"a@x.io": "b@x.io"}
    assert stored["mapping"]["allow_existing"] == ["z@x.io"] and stored["audience"] == "owner"
    api_on["fail"] = True
    down = await mfa_client.post(
        f"{BASE}/{job.id}/apply", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert down.status_code == 503


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "running"},
        {"status": "failed"},
        {"plan_json": None},
        {"plan_json": sample_report(ok=False)},
    ],
)
async def test_apply_refuses_unready_jobs(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    changes: dict[str, Any],
) -> None:
    owner = await member(db_session)
    job = await seeded_import(db_session, owner, **changes)
    response = await mfa_client.post(
        f"{BASE}/{job.id}/apply", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert response.status_code == 409 and code(response) == "import_not_applicable"


async def test_failed_apply_with_a_checkpoint_resumes(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    api_on: dict[str, Any],
) -> None:
    owner = await member(db_session)
    job = await seeded_import(
        db_session,
        owner,
        status="failed",
        checkpoint_json=ApplyState(target_org=UUID(int=5)).to_json(),
    )
    response = await mfa_client.post(
        f"{BASE}/{job.id}/apply", headers=hdr(owner), json={"passphrase": PASS}
    )
    assert response.status_code == 202
    rows = (await db_session.execute(select(AuditLog.metadata_json))).scalars().all()
    assert any(r.get("resume") is True for r in rows)


async def test_finalize_before_all_bytes_arrived(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner = await member(db_session)
    job_id = await start(mfa_client, owner, 16)
    await mfa_client.put(
        f"{BASE}/{job_id}/chunks", params={"offset": 0}, headers=hdr(owner), content=b"01234567"
    )
    early = await mfa_client.post(
        f"{BASE}/{job_id}/finalize", headers=hdr(owner), json={"total_size": 16, "sha256": "a" * 64}
    )
    assert early.status_code == 409 and early.json()["detail"]["received"] == 8
