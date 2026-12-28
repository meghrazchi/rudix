"""Unit tests of the import validation pieces that the scenarios do not reach (R17-06)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.base import Base
from app.domains.portability.services.import_ import db_checks, embedding, upload
from app.domains.portability.services.import_.fk import ForeignKeySink
from app.domains.portability.services.import_.followups import build_follow_ups
from app.domains.portability.services.import_.legacy import is_legacy_artifact
from app.domains.portability.services.import_.rows import _is_required
from app.domains.portability.services.import_.sinks import Facts, FactsSink, Issues
from app.domains.vector_index.services import generation_service
from app.models.connector import ConnectorProvider
from app.models.organization import Organization
from app.models.user import User
from tests.portability_import_support import FakeStore


@pytest.fixture(autouse=True)
def small_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "portability_upload_min_part_bytes", 1)


async def test_reference_checks(db_session: AsyncSession) -> None:
    provider = ConnectorProvider(key=f"p-{uuid4().hex[:6]}", display_name="P")
    db_session.add(provider)
    await db_session.flush()
    facts = Facts()
    facts.provider_ids.update({provider.id: 2, uuid4(): 3, None: 1})
    facts.permissions.update({"api_keys:list": 1, "future:thing": 2})
    facts.flags.update({"agents": 1, "future_flag": 4})
    issues = Issues()
    skipped = await db_checks.check_references(db_session, facts, issues)
    by_code = {i.code: i for i in issues.items}
    assert by_code["connector_provider_missing"].severity == "error"
    assert by_code["connector_provider_missing"].count == 3
    assert by_code["unknown_permission"].count == 2 and by_code["unknown_flag"].count == 4
    assert {(s.table, s.count) for s in skipped} == {
        ("custom_role_permissions", 2),
        ("org_feature_flag_overrides", 4),
    }
    clean = Issues()
    assert await db_checks.check_references(db_session, Facts(), clean) == []
    assert clean.items == []


async def test_identity_preview_is_capped_and_detects_id_conflicts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = Organization(name="T", slug=f"t-{uuid4().hex[:6]}")
    db_session.add(org)
    await db_session.flush()
    existing = User(
        organization_id=org.id, external_auth_id=f"x-{uuid4().hex}", email="Known@Example.com"
    )
    db_session.add(existing)
    await db_session.flush()
    facts = Facts()
    facts.users = [
        (uuid4(), "known@example.com"),  # matched by email
        (existing.id, "other@example.com"),  # same id, different email: id conflict
        (uuid4(), "new-1@example.com"),
        (uuid4(), "new-2@example.com"),
    ]
    monkeypatch.setattr(settings, "portability_plan_sample_size", 2)
    plan = await db_checks.check_identity(db_session, facts, Issues())
    assert (plan.users_in_archive, plan.matched, plan.to_create) == (4, 1, 3)
    assert plan.id_conflicts == 1 and plan.sample_truncated and len(plan.sample) == 2
    assert [e.email for e in plan.sample] == ["known@example.com", "new-1@example.com"]
    assert plan.sample[0].status == "matched"


def test_facts_sink_reads_the_tables_it_cares_about() -> None:
    sink = FactsSink()
    sink.rows("organizations", [{"name": "N", "slug": "s"}])
    sink.rows("users", [{"id": 1, "email": " A@B.com "}, {"id": 2}])
    sink.rows("organization_members", [{}, {}])
    sink.rows("connector_connections", [{"provider_id": "p"}])
    sink.rows("custom_role_permissions", [{"permission": "x"}])
    sink.rows("org_feature_flag_overrides", [{"flag_name": "f"}])
    sink.rows("org_domain_verifications", [{"domain": " Acme.IO "}, {"domain": " "}, {}])
    sink.rows("org_sso_configs", [{"domain": "sso.io"}])
    sink.rows("org_quota_policy", [{"limits": {"seats": {}}}, {"limits": None}])
    sink.rows("documents", [{"id": 1}])  # not interesting
    facts = sink.facts
    assert (facts.org_name, facts.org_slug) == ("N", "s")
    assert facts.users == [(1, "a@b.com")] and facts.members == 2 and facts.connections == 1
    assert facts.domains == {"acme.io", "sso.io"} and len(facts.quota_limits) == 1
    assert facts.permissions["x"] == 1 and facts.flags["f"] == 1


def test_foreign_key_sink_ignores_instance_parents_and_orders_late_parents() -> None:
    issues = Issues()
    tables = Base.metadata.tables
    sink = ForeignKeySink(tables, {"connector_connections"}, issues, partial=False)
    sink.rows("connector_connections", [{"provider_id": uuid4()}])
    sink.end_table("connector_connections")
    sink.finish()
    assert issues.items == []  # checked against the target by the reference checks
    # a child that arrives before its parent is checked when the parent ends
    both = ForeignKeySink(tables, {"documents", "document_chunks"}, issues, partial=False)
    doc = uuid4()
    both.rows("document_chunks", [{"document_id": doc, "parent_chunk_id": None}])
    both.rows("documents", [{"id": doc}])
    both.end_table("documents")
    both.end_table("document_chunks")
    both.finish()
    assert issues.items == []


def test_required_column_rules() -> None:
    table = Table(
        "t",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("a", String, nullable=False),
        Column("b", String, nullable=False, default="x"),
        Column("c", String),
    )
    assert [_is_required(table, n) for n in "id a b c".split()] == [False, True, False, False]


def test_follow_ups_only_for_tables_with_rows() -> None:
    result = build_follow_ups({"api_keys": 2, "webhooks": 0}, new_users=0)
    assert [f.code for f in result] == ["rotate_api_keys"]
    assert [f.code for f in build_follow_ups({}, new_users=3)] == ["set_passwords"]


async def test_target_embedding_uses_the_active_generation_or_the_legacy_collection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = generation_service.GenerationTarget(
        collection_name="c", embedding_model="m-1", vector_size=8, generation=3
    )

    async def snapshot(*, force: bool = False) -> Any:
        return SimpleNamespace(active=active)

    monkeypatch.setattr(generation_service, "registry", SimpleNamespace(snapshot=snapshot))
    info = await embedding.target_embedding()
    assert info is not None and (info.model, info.vector_size) == ("m-1", 8)

    async def none_active(*, force: bool = False) -> Any:
        return SimpleNamespace(active=None)

    monkeypatch.setattr(generation_service, "registry", SimpleNamespace(snapshot=none_active))
    legacy = await embedding.target_embedding()
    assert legacy is not None and legacy.model == generation_service.legacy_target().embedding_model


def test_legacy_sniffing(tmp_path: Any) -> None:
    from app.domains.admin.services.portability_service import EXPORT_SCHEMA_VERSION

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"schema_version": EXPORT_SCHEMA_VERSION}))
    assert is_legacy_artifact(good)
    for name, content in (
        ("other.json", '{"schema_version": "other"}'),
        ("list.json", "[1]"),
        ("text.txt", "hello"),
        ("broken.json", '{"schema_version": '),
    ):
        path = tmp_path / name
        path.write_text(content)
        assert not is_legacy_artifact(path)
    assert not is_legacy_artifact(tmp_path / "missing")


def test_legacy_sniffing_refuses_huge_files(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.import_ import legacy

    path = tmp_path / "big.json"
    path.write_text('{"schema_version": "x"}')
    monkeypatch.setattr(legacy, "MAX_LEGACY_BYTES", 5)
    assert not legacy.is_legacy_artifact(path)


async def test_closed_upload_refuses_chunks(db_session: AsyncSession) -> None:
    from app.models.portability import WorkspacePortabilityJob

    org = Organization(name="U", slug=f"u-{uuid4().hex[:6]}")
    db_session.add(org)
    await db_session.flush()
    job = await upload.create_import_job(
        db_session, organization_id=org.id, user_id=None, total_size=10
    )
    job.stage = "verifying"
    await db_session.flush()
    assert isinstance(job, WorkspacePortabilityJob)
    with pytest.raises(upload.UploadClosed):
        await upload.append_chunk(
            db_session,
            FakeStore(),
            organization_id=org.id,
            job_id=job.id,
            offset=0,
            data=b"x",
        )


def test_row_sink_defaults_do_nothing() -> None:
    from app.domains.portability.services.import_.sinks import RowSink

    sink = RowSink()
    sink.rows("documents", [])
    sink.end_table("documents")
    sink.finish()
