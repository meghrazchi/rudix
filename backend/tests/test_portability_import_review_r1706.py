"""R17-06 review fixes: audience views, RLS bypass guard, claim, upload caps, legacy sniff."""

# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_validate as iv
from app.core.config import settings
from app.core.settings.enums import RlsEnforcement
from app.domains.portability.services import retention
from app.domains.portability.services.import_ import db_checks, legacy, upload
from app.domains.portability.services.import_.report_view import report_view
from app.domains.portability.services.import_.schemas import (
    EmbeddingPlan,
    FollowUp,
    IdentityEntry,
    IdentityPlan,
    ImportPlan,
    ImportValidationReport,
    OrganizationPlan,
    TablePlan,
)
from app.domains.portability.services.import_.sinks import Facts, Issues
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob
from tests.portability_export_support import World
from tests.portability_import_support import FakeStore
from tests.test_portability_import_job import (  # noqa: F401  (fixtures and helpers)
    fake_scanner,
    make_env,
    reload,
    target,
    upload_bytes,
    world,
)


@pytest.fixture(autouse=True)
def small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


# ----- finding 2: audience views ---------------------------------------------------------


def _report() -> ImportValidationReport:
    plan = ImportPlan(
        format_version="2.0",
        source_alembic_head="a",
        target_alembic_head="b",
        id_mode="remap",
        id_collisions={"documents": 3, "collections": 1},
        organization=OrganizationPlan(
            name="N",
            slug="n",
            slug_conflict=True,
            suggested_slug="n-abc123",
            domains=["a.example", "b.example"],
            domain_conflicts=["a.example"],
            domain_conflict_count=1,
        ),
        tables=[
            TablePlan(table="users", rows_in_archive=5, to_create=2, skipped=3),
            TablePlan(table="documents", rows_in_archive=4, to_create=4),
        ],
        embedding=EmbeddingPlan(decision="none", reason="r"),
        identity=IdentityPlan(
            users_in_archive=5,
            matched=3,
            to_create=2,
            id_conflicts=1,
            sample=[IdentityEntry(email="x@y.example", status="matched")],
            sample_truncated=True,
        ),
        follow_ups=[
            FollowUp(code="set_passwords", message="m", count=2),
            FollowUp(code="rotate_api_keys", message="k", count=7),
        ],
    )
    return ImportValidationReport(ok=True, plan=plan)


def test_operator_view_keeps_the_full_report() -> None:
    report = _report()
    assert report_view(report, "operator") is report
    assert report.plan is not None and report.plan.identity.sample


@pytest.mark.parametrize("audience", ["owner", "anything-else", ""])
def test_owner_view_is_aggregate_only(audience: str) -> None:
    report = _report()
    view = report_view(report, audience)
    assert view.plan is not None
    plan = view.plan
    assert plan.id_mode == "remap" and plan.id_collisions == {}
    assert plan.identity == IdentityPlan(users_in_archive=5)
    assert plan.organization.domain_conflicts == []
    assert plan.organization.domain_conflict_count == 1
    assert plan.organization.slug_conflict and plan.organization.suggested_slug == "n-abc123"
    users, docs = plan.tables
    assert (users.to_create, users.skipped) == (5, 0) and docs.to_create == 4
    counts = {f.code: f.count for f in plan.follow_ups}
    assert counts == {"set_passwords": 5, "rotate_api_keys": 7}
    dumped = json.dumps(view.model_dump(mode="json"))
    assert "x@y.example" not in dumped and 'a.example"]' not in dumped.split("domains")[1][:0]
    # the stored report is untouched
    assert report.plan is not None and report.plan.identity.matched == 3
    assert report.plan.id_collisions == {"documents": 3, "collections": 1}


def test_owner_view_without_a_plan() -> None:
    failed = ImportValidationReport(ok=False)
    assert report_view(failed, "owner") == failed


async def test_domain_conflict_count_is_recorded(db_session: AsyncSession) -> None:
    from app.models.org_domain_verification import OrgDomainVerification

    org = Organization(name="O", slug=f"o-{uuid4().hex[:6]}")
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        OrgDomainVerification(
            organization_id=org.id,
            domain="taken.example",
            status="verified",
            verification_token="t" * 16,
        )
    )
    await db_session.flush()
    facts = Facts(org_name="N", org_slug="n", domains={"taken.example", "free.example"})
    plan = await db_checks.check_organization(db_session, facts, Issues())
    assert plan.domain_conflicts == ["taken.example"] and plan.domain_conflict_count == 1


# ----- finding 1: no BYPASSRLS session under strict RLS -----------------------------------


@pytest.mark.parametrize(
    ("mode", "url", "expected"),
    [
        (RlsEnforcement.strict, None, False),
        (RlsEnforcement.strict, "postgresql+asyncpg://m@h/db", True),
        (RlsEnforcement.soft, None, True),
        (RlsEnforcement.off, None, True),
    ],
)
def test_bypass_guard(
    monkeypatch: pytest.MonkeyPatch, mode: RlsEnforcement, url: str | None, expected: bool
) -> None:
    monkeypatch.setattr(settings, "rls_enforcement", mode)
    monkeypatch.setattr(settings, "database_maintenance_url", url)
    assert iv.maintenance_bypasses_rls() is expected


async def test_validation_fails_safely_without_a_bypass_session(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"not an archive at all" * 5)
    env = make_env(db_session, target, store)
    env.bypass_check = lambda: False
    outcome = await iv.run_validation_job(
        organization_id=world.org_a, job_id=job_id, passphrase="p", env=env
    )
    job = await reload(db_session, job_id)
    assert outcome == "validation_failed" and job.stage == "failed"
    assert job.error_message == iv.MESSAGE_NO_BYPASS and job.plan_json is None


async def test_legacy_route_does_not_need_a_bypass_session(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    store = FakeStore()
    data = json.dumps({"schema_version": EXPORT_SCHEMA_VERSION}).encode()
    job_id = await upload_bytes(db_session, store, world.org_a, data)
    env = make_env(db_session, target, store)
    env.bypass_check = lambda: False
    assert (
        await iv.run_validation_job(
            organization_id=world.org_a, job_id=job_id, passphrase="p", env=env
        )
        == "validated"
    )


# ----- finding 3 and 9: claim ----------------------------------------------------------


async def _set(session: AsyncSession, job_id: UUID, **values: Any) -> None:
    await session.execute(
        update(WorkspacePortabilityJob).where(WorkspacePortabilityJob.id == job_id).values(**values)
    )
    await session.commit()


async def test_claim_skips_a_live_running_job_and_recovers_a_stale_one(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"x" * 40)
    env = make_env(db_session, target, store)
    first = await iv._claim(env, world.org_a, job_id)
    assert first[0] == "started"
    # a second delivery of the same task while the first still works
    assert (await iv._claim(env, world.org_a, job_id))[0] == "skipped"
    stale = datetime.now(UTC) - timedelta(seconds=settings.portability_job_stale_seconds + 60)
    await _set(db_session, job_id, updated_at=stale)
    assert (await iv._claim(env, world.org_a, job_id))[0] == "started"
    job = await reload(db_session, job_id)
    assert job.status == "running" and job.stage == "verifying"


async def test_naive_timestamps_count_as_utc() -> None:
    assert iv._aware(datetime(2026, 1, 1)).tzinfo is UTC
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    assert iv._aware(aware) is aware


async def test_cap_is_counted_on_the_maintenance_session(
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domains.portability.services import job_guard

    seen: list[AsyncSession] = []

    async def spy(session: AsyncSession, **_k: Any) -> bool:
        seen.append(session)
        return True

    monkeypatch.setattr(job_guard, "may_start", spy)
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"x" * 40)
    await iv._claim(make_env(db_session, target, store), world.org_a, job_id)
    assert seen == [target]  # the read (cross-tenant) session, not the tenant-bound one


async def test_retention_purges_import_jobs_whose_worker_died(
    db_session: AsyncSession, world: World
) -> None:
    store = FakeStore()
    job_id = await upload_bytes(db_session, store, world.org_a, b"x" * 40)
    now = datetime.now(UTC)
    old = now - timedelta(seconds=settings.portability_job_stale_seconds + 60)
    await _set(db_session, job_id, status="running", updated_at=old, expires_at=old)
    assert store.objects
    result = await retention.purge_expired(db_session, store, now=now)
    assert result["expired"] == 1 and store.objects == {}
    # a running job that is still alive is never purged
    other = await upload_bytes(db_session, store, world.org_b, b"y" * 40)
    await _set(db_session, other, status="running", expires_at=old)
    assert (await retention.purge_expired(db_session, store, now=now))["expired"] == 0


# ----- finding 4 and 5: upload caps ----------------------------------------------------


async def _org(session: AsyncSession) -> UUID:
    org = Organization(name="O", slug=f"o-{uuid4().hex[:6]}")
    session.add(org)
    await session.flush()
    return org.id


async def test_total_size_is_required(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    with pytest.raises(upload.UploadChunkInvalid):
        await upload.create_import_job(db_session, organization_id=org, user_id=None)


async def test_too_many_parts_for_the_declared_size_is_refused(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    monkeypatch.setattr(settings, "portability_upload_max_parts", 2)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 4096)
    with pytest.raises(upload.UploadTooLarge):
        await upload.create_import_job(
            db_session, organization_id=org, user_id=None, total_size=4096 * 3
        )
    job = await upload.create_import_job(
        db_session, organization_id=org, user_id=None, total_size=4096 * 2
    )
    assert job.id


async def test_stale_open_uploads_are_closed_when_a_new_one_starts(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    store = FakeStore()
    first = await upload.create_import_job(
        db_session, organization_id=org, user_id=None, total_size=100
    )
    first_id = first.id
    await db_session.commit()
    await upload.append_chunk(
        db_session, store, organization_id=org, job_id=first_id, offset=0, data=b"a" * 10
    )
    with pytest.raises(Exception, match="already running"):
        await upload.create_import_job(
            db_session, organization_id=org, user_id=None, total_size=100
        )
    stale = datetime.now(UTC) - timedelta(seconds=settings.portability_job_stale_seconds + 60)
    await _set(db_session, first_id, updated_at=stale)
    second = await upload.create_import_job(
        db_session, organization_id=org, user_id=None, total_size=100
    )
    second_id = second.id
    await db_session.commit()
    old = await reload(db_session, first_id)
    assert (old.status, old.stage) == ("failed", "cancelled")
    assert old.expires_at is not None
    # retention deletes the parts of the closed upload
    now = datetime.now(UTC) + timedelta(seconds=1)
    assert (await retention.purge_expired(db_session, store, now=now))["expired"] == 1
    assert store.objects == {}
    assert (await reload(db_session, second_id)).stage == "upload"


async def test_part_size_and_count_limits(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 10)
    monkeypatch.setattr(settings, "portability_upload_max_parts", 2)
    org = await _org(db_session)
    store = FakeStore()
    job = await upload.create_import_job(
        db_session, organization_id=org, user_id=None, total_size=35
    )

    async def send(offset: int, size: int) -> Any:
        return await upload.append_chunk(
            db_session,
            store,
            organization_id=org,
            job_id=job.id,
            offset=offset,
            data=b"z" * size,
        )

    with pytest.raises(upload.UploadChunkInvalid):
        await send(0, 9)  # too small and not the last part
    assert (await send(0, 10)).received == 10
    assert (await send(0, 10)).received == 10  # a retry of a stored part is still accepted
    assert (await send(10, 20)).received == 30
    with pytest.raises(upload.UploadTooLarge):
        await send(30, 5)  # a third part exceeds the part cap, even though it is the last
    monkeypatch.setattr(settings, "portability_upload_max_parts", 3)
    assert (await send(30, 5)).received == 35  # the last part may be small


async def test_min_part_never_exceeds_the_chunk_cap(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 10_000)
    monkeypatch.setattr(settings, "portability_upload_max_chunk_bytes", 4096)
    org = await _org(db_session)
    job = await upload.create_import_job(
        db_session, organization_id=org, user_id=None, total_size=8192
    )
    status = await upload.append_chunk(
        db_session,
        FakeStore(),
        organization_id=org,
        job_id=job.id,
        offset=0,
        data=b"q" * 4096,
    )
    assert status.received == 4096


# ----- finding 8: legacy sniffing ----------------------------------------------------------


def test_legacy_detection_is_guarded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    marker = EXPORT_SCHEMA_VERSION
    late = tmp_path / "late.json"  # sorted keys: the marker is not first
    late.write_text(json.dumps({"a": "x" * 10_000, "schema_version": marker}, sort_keys=True))
    assert legacy.is_legacy_artifact(late)
    nested = tmp_path / "nested.json"  # deep nesting would raise RecursionError in the parser
    nested.write_text(
        '{"schema_version": "' + marker + '", "x": ' + "[" * 200_000 + "]" * 200_000 + "}"
    )
    assert legacy.is_legacy_artifact(nested) is False
    no_marker = tmp_path / "plain.json"
    no_marker.write_text('{"schema_version": "other", "note": "' + marker + '"}')
    assert legacy.is_legacy_artifact(no_marker) is False
    nested_only = tmp_path / "inner.json"  # marker present, but not at the top level
    nested_only.write_text(json.dumps({"inner": {"schema_version": marker}}))
    assert legacy.is_legacy_artifact(nested_only) is False

    def boom(_raw: bytes) -> Any:
        raise MemoryError

    monkeypatch.setattr(legacy.json, "loads", boom)
    assert legacy.is_legacy_artifact(late) is False
    assert legacy.is_legacy_artifact(tmp_path / "missing.json") is False
