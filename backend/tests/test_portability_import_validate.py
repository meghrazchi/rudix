"""Import validation and dry run over real exports (R17-06)."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.portability.archive.manifest import EmbeddingInfo
from app.domains.portability.services.import_.schemas import ImportValidationReport
from app.domains.portability.services.import_.validator import validate_archive
from app.domains.portability.upcasters import BASELINE_REVISION
from app.models.org_domain_verification import OrgDomainVerification
from tests.portability_archive_support import PASSPHRASE, build_archive
from tests.portability_export_support import World, seed_world
from tests.portability_import_support import (
    TARGET_EMBEDDING,
    FakeClam,
    export_org,
    make_validation_deps,
    rewrite_archive,
    scanner,
    target_db,
)


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await seed_world(db_session)


@pytest.fixture
async def target(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[AsyncSession]:
    async for session in target_db(sqlite_template_db, tmp_path):
        yield session


@pytest.fixture
async def archive(db_session: AsyncSession, world: World) -> bytes:
    return await export_org(db_session, world)


async def run(
    data: bytes, session: AsyncSession, passphrase: str = PASSPHRASE, **kwargs: Any
) -> ImportValidationReport:
    deps = make_validation_deps(session, **kwargs)
    return await validate_archive(io.BytesIO(data), passphrase, deps)


def codes(report: ImportValidationReport, severity: str = "error") -> list[str]:
    return [
        i.code
        for i in getattr(report, {"error": "errors", "warning": "warnings"}.get(severity, "infos"))
    ]


async def test_valid_archive_validates_and_plans(archive: bytes, target: AsyncSession) -> None:
    stages: list[str] = []
    seen: list[str] = []
    report = await run(archive, target, stages=stages, checkpoints=seen)
    assert report.errors == [] and report.ok and report.plan is not None
    plan = report.plan
    assert stages == ["verifying", "validating"] and "documents" in seen
    assert plan.id_mode == "preserve" and plan.id_collisions == {}
    by_table = {t.table: t for t in plan.tables}
    assert by_table["documents"].to_create == 3
    assert by_table["api_keys"].status_override == {"status": "revoked"}
    assert "key_hash" in by_table["api_keys"].reissued_columns
    assert plan.identity.users_in_archive == 2 and plan.identity.to_create == 2
    assert {e.status for e in plan.identity.sample} == {"to_create"}
    assert by_table["users"].to_create == 2 and by_table["users"].skipped == 0
    assert plan.objects.in_archive == 2 and plan.objects.scanned == 2
    assert plan.objects.unavailable_references == 1  # the document whose file was missing
    assert {f.code for f in plan.follow_ups} == {"rotate_api_keys", "set_passwords"}
    assert plan.embedding.decision == "re_embed" and plan.embedding.chunks_to_embed == 2
    assert not plan.organization.slug_conflict
    assert all(c.status == "passed" for c in report.checks)
    assert report.archive.format_version == "2.0" and report.archive.total_rows > 0
    # the report round trips as the JSON stored on the job
    assert ImportValidationReport.model_validate(report.model_dump(mode="json")) == report


async def test_importing_back_into_the_source_instance_remaps_ids(
    archive: bytes, db_session: AsyncSession, world: World
) -> None:
    report = await run(archive, db_session)
    assert report.ok and report.plan is not None
    plan = report.plan
    assert plan.id_mode == "remap"
    assert plan.id_collisions["documents"] == 3 and "organizations" not in plan.id_collisions
    assert plan.organization.slug_conflict and plan.organization.suggested_slug
    assert "slug_conflict" in codes(report, "warning")
    # identity: both users exist on the target already, matched by email
    assert plan.identity.matched == 2 and plan.identity.to_create == 0
    assert {e.status for e in plan.identity.sample} == {"matched"}
    users = next(t for t in plan.tables if t.table == "users")
    assert users.to_create == 0 and users.skipped == 2
    assert "set_passwords" not in {f.code for f in plan.follow_ups}


async def test_wrong_passphrase_and_tampering_are_safe_errors(
    archive: bytes, target: AsyncSession
) -> None:
    wrong = await run(archive, target, passphrase="not the passphrase at all")
    assert not wrong.ok and wrong.plan is None
    assert wrong.errors[0].code == "archive_decrypt_failed"
    tampered = bytearray(archive)
    tampered[len(tampered) // 2] ^= 0xFF
    broken = await run(bytes(tampered), target)
    assert not broken.ok and broken.plan is None and broken.errors[0].code.startswith("archive_")
    truncated = await run(archive[: len(archive) // 2], target)
    assert not truncated.ok and truncated.errors[0].code.startswith("archive_")
    not_an_archive = await run(b"just some text", target)
    assert not not_an_archive.ok


async def test_newer_major_is_refused(target: AsyncSession) -> None:
    data = build_archive()
    major = rewrite_archive(data, format_version="3.0")
    report = await run(major, target)
    assert not report.ok and report.errors[0].code == "archive_version_unsupported"


async def test_newer_alembic_head_is_refused_with_the_minimum_version(
    archive: bytes, target: AsyncSession
) -> None:
    newer = rewrite_archive(archive, alembic_head="29991231_0001", source_app_version="9.9.0")
    report = await run(newer, target)
    assert not report.ok and report.plan is None
    assert report.errors[0].code == "archive_newer_than_target"
    assert "9.9.0" in report.errors[0].message
    assert report.checks[2].name == "schema_revision" and report.checks[2].status == "failed"


async def test_newer_minor_warns(archive: bytes, target: AsyncSession) -> None:
    report = await run(rewrite_archive(archive, format_version="2.7"), target)
    assert report.ok and "format_newer_minor" in codes(report, "warning")


async def test_unknown_and_unimported_tables_are_skipped_and_listed(
    archive: bytes, target: AsyncSession
) -> None:
    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        tables["future_widgets"] = [{"id": "1"}]
        tables["billing_customers"] = [{"id": "2"}]

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert report.ok and report.plan is not None
    assert report.plan.unknown_tables == ["future_widgets"]
    assert {"unknown_table", "unexpected_table"} <= set(codes(report, "warning"))
    assert "future_widgets" not in {t.table for t in report.plan.tables}


async def test_unknown_missing_and_invalid_columns(archive: bytes, target: AsyncSession) -> None:
    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        for row in tables["documents"]:
            row["column_from_the_future"] = 1
            row.pop("filename")
        tables["citations"][0]["created_at"] = "not a time"

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert not report.ok
    assert {"missing_required_column", "invalid_row_value"} <= set(codes(report))
    assert "unknown_columns_skipped" in codes(report, "warning")
    assert report.plan is not None
    docs = next(t for t in report.plan.tables if t.table == "documents")
    assert (
        docs.skipped_columns == ["column_from_the_future"] and "filename" in docs.defaulted_columns
    )


async def test_table_written_at_an_unknown_revision_is_an_error(
    archive: bytes, target: AsyncSession
) -> None:
    report = await run(rewrite_archive(archive, revisions={"documents": "bogus_rev"}), target)
    assert "unknown_table_revision" in codes(report)


async def test_dangling_foreign_keys(archive: bytes, target: AsyncSession, world: World) -> None:
    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        tables["documents"] = [d for d in tables["documents"] if d["id"] != str(world.doc_a1)]
        tables["document_chunks"][0]["parent_chunk_id"] = str(uuid4())  # self reference

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert not report.ok
    dangling = {
        (i.table, i.column): i.count for i in report.errors if i.code == "dangling_reference"
    }
    assert dangling[("document_chunks", "document_id")] == 2
    assert dangling[("citations", "document_id")] == 1
    assert dangling[("document_chunks", "parent_chunk_id")] == 1
    # rows that miss their parent are an error even in an archive exported with filters
    partial = await run(rewrite_archive(archive, edit=edit, options={"partial": True}), target)
    assert not partial.ok and "dangling_reference" in codes(partial, "error")


async def test_references_to_users_outside_the_archive_are_counted_not_errors(
    archive: bytes, target: AsyncSession
) -> None:
    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        tables["documents"][0]["uploaded_by_user_id"] = str(uuid4())

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert report.ok and report.plan is not None and report.plan.unmapped_user_references >= 1
    assert "unmapped_user_references" in codes(report, "info")


async def test_missing_parent_table_file_is_a_dangling_reference(
    archive: bytes, target: AsyncSession
) -> None:
    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        del tables["documents"]

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert "dangling_reference" in codes(report, "error")
    # only a parent table missing as a whole is tolerated, and only in a filtered archive
    partial = await run(rewrite_archive(archive, edit=edit, options={"partial": True}), target)
    assert "dangling_reference" in codes(partial, "warning")


async def test_embedding_reuse_and_reeembed_decisions(archive: bytes, target: AsyncSession) -> None:
    same = EmbeddingInfo(model="test-model", vector_size=3, distance="Cosine")
    vectors = [{"id": "p1", "vector": [0.1, 0.2, 0.3], "payload": {}}]
    features = ["relational", "objects", "vectors"]

    def archive_with(info: EmbeddingInfo | None) -> bytes:
        return rewrite_archive(archive, vectors=vectors, embedding=info, features=features)

    reuse = await run(archive_with(same), target)
    assert reuse.plan is not None and reuse.plan.embedding.decision == "reuse"
    assert reuse.plan.embedding.vector_points == 1
    other_model = await run(archive_with(same.model_copy(update={"model": "other"})), target)
    assert other_model.plan is not None
    assert other_model.plan.embedding.decision == "re_embed"
    assert "model" in other_model.plan.embedding.reason
    both = await run(
        archive_with(same.model_copy(update={"vector_size": 9, "distance": "Dot"})), target
    )
    assert both.plan is not None and "vector size, distance" in both.plan.embedding.reason

    async def no_target() -> EmbeddingInfo | None:
        return None

    unknown = await run(archive_with(same), target, target_embedding=no_target)
    assert unknown.plan is not None and unknown.plan.embedding.decision == "re_embed"


async def test_embedding_none_when_there_is_nothing_to_embed(target: AsyncSession) -> None:
    report = await run(
        rewrite_archive(build_archive(tables={"documents": []}), alembic_head=BASELINE_REVISION),
        target,
    )
    # an archive without chunks and vectors has no embedding work
    assert report.plan is not None and report.plan.embedding.decision == "none"
    assert TARGET_EMBEDDING.model == report.plan.embedding.target.model  # type: ignore[union-attr]


async def test_malware_scan_outcomes(
    archive: bytes, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    infected = rewrite_archive(archive, extra_objects=[b"x EICAR y"])
    clam = FakeClam()
    report = await run(infected, target, scan=scanner(clam))
    assert not report.ok and "malware_detected" in codes(report)
    assert report.errors[0].count == 1 and "EICAR" not in report.errors[0].message
    assert len(clam.scanned) == 3

    # a scanner that fails is a warning while the scan policy is not strict ...
    down = await run(archive, target, scan=scanner(FakeClam(fail=True)))
    assert down.ok and "malware_scan_bypassed" in codes(down, "warning")
    assert down.plan is not None and down.plan.objects.unscanned == 2
    # ... and an error when the policy requires a clean result
    monkeypatch.setattr(settings, "malware_scan_required", True)
    strict = await run(archive, target, scan=scanner(FakeClam(fail=True)))
    assert not strict.ok and "malware_scan_failed" in codes(strict)
    # an object too big to read into memory counts as a scan error
    monkeypatch.setattr(settings, "portability_scan_max_object_bytes", 1024)
    big = await run(archive, target, scan=scanner(FakeClam()))
    assert "malware_scan_failed" in codes(big)
    monkeypatch.setattr(settings, "malware_scan_max_bytes", 10)
    assert (await run(archive, target, scan=scanner(FakeClam()))).ok is False


async def test_malware_scan_disabled_is_a_warning_and_nothing_is_read(
    archive: bytes, target: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "malware_scan_enabled", False)
    clam = FakeClam()
    report = await run(archive, target, scan=scanner(clam))
    assert report.ok and codes(report, "warning").count("malware_scan_disabled") == 1
    assert clam.scanned == []
    assert next(c for c in report.checks if c.name == "malware_scan").status == "skipped"


async def test_domain_conflicts_and_quota(
    archive: bytes, target: AsyncSession, world: World
) -> None:
    target.add(
        OrgDomainVerification(
            organization_id=(await _other_org(target)),
            domain="acme.example",
            status="verified",
            verification_token=uuid4().hex,
        )
    )
    await target.commit()

    def edit(tables: dict[str, list[dict[str, Any]]]) -> None:
        tables["org_domain_verifications"] = [
            {
                "id": str(uuid4()),
                "organization_id": str(world.org_a),
                "domain": "Acme.Example",
                "status": "verified",
            }
        ]
        tables["org_quota_policy"] = [
            {
                "id": str(uuid4()),
                "organization_id": str(world.org_a),
                "limits": {"seats": {"hard_limit": 1}, "connectors": {"hard_limit": "x"}},
                "version": 1,
            }
        ]

    report = await run(rewrite_archive(archive, edit=edit), target)
    assert report.plan is not None
    assert report.plan.organization.domain_conflicts == ["acme.example"]
    assert "domain_conflict" in codes(report, "warning")
    assert "quota_exceeded" in codes(report, "warning")
    assert "reverify_domains" in {f.code for f in report.plan.follow_ups}


async def _other_org(session: AsyncSession) -> Any:
    from app.models.organization import Organization

    org = Organization(name="Other", slug=f"other-{uuid4().hex[:6]}")
    session.add(org)
    await session.flush()
    return org.id


async def test_infected_objects_are_summarized(archive: bytes, target: AsyncSession) -> None:
    many = rewrite_archive(archive, extra_objects=[f"EICAR {i}".encode() for i in range(5)])
    report = await run(many, target, scan=scanner(FakeClam()))
    assert not report.ok and report.errors[0].count == 5
    assert report.errors[0].message.count(",") == 2  # at most three object prefixes are named
