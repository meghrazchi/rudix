import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ab_testing.repositories.ab_testing import AbTestingRepository

repo = AbTestingRepository()
ORG = uuid4()
OTHER_ORG = uuid4()


async def _experiment(db: AsyncSession, org=ORG, name="exp"):
    exp = await repo.create_experiment(
        db,
        organization_id=org,
        name=name,
        description=None,
        evaluation_set_id=uuid4(),
        metrics_config={"k": 1},
        created_by_id=None,
    )
    await db.commit()
    return exp


async def _variant(db: AsyncSession, experiment_id, label="A"):
    variant = await repo.create_variant(
        db,
        experiment_id=experiment_id,
        label=label,
        description="d",
        rag_profile_id=None,
        rag_profile_version=None,
        prompt_template_version_id=None,
        model_profile_key="m",
        config_snapshot={"top_k": 3},
    )
    await db.commit()
    return variant


@pytest.mark.asyncio
async def test_experiment_crud_and_org_scoping(db_session: AsyncSession) -> None:
    exp = await _experiment(db_session, name="first")
    await _experiment(db_session, org=OTHER_ORG, name="foreign")
    await _variant(db_session, exp.id)

    fetched = await repo.get_experiment(db_session, experiment_id=exp.id, organization_id=ORG)
    assert fetched is not None and [v.label for v in fetched.variants] == ["A"]
    assert (
        await repo.get_experiment(db_session, experiment_id=exp.id, organization_id=OTHER_ORG)
    ) is None

    listed = await repo.list_experiments(db_session, organization_id=ORG)
    assert [e.name for e in listed] == ["first"]
    assert await repo.count_experiments(db_session, organization_id=ORG) == 1
    assert await repo.list_experiments(db_session, organization_id=ORG, limit=1, offset=1) == []

    updated = await repo.update_experiment(
        db_session,
        exp,
        name="renamed",
        description="new",
        metrics_config={"k": 2},
        status="running",
    )
    assert (updated.name, updated.description, updated.status) == ("renamed", "new", "running")
    assert updated.metrics_config == {"k": 2}
    unchanged = await repo.update_experiment(db_session, exp)
    assert unchanged.name == "renamed" and unchanged.status == "running"

    await repo.delete_experiment(db_session, exp)
    await db_session.commit()
    assert await repo.count_experiments(db_session, organization_id=ORG) == 0
    assert await repo.count_experiments(db_session, organization_id=OTHER_ORG) == 1


@pytest.mark.asyncio
async def test_variant_lookup_approval_and_delete(db_session: AsyncSession) -> None:
    exp = await _experiment(db_session)
    other = await _experiment(db_session, name="other")
    variant = await _variant(db_session, exp.id)

    assert await repo.get_variant(db_session, variant_id=variant.id, experiment_id=exp.id)
    assert (
        await repo.get_variant(db_session, variant_id=variant.id, experiment_id=other.id)
    ) is None

    approver = uuid4()
    when = datetime(2026, 1, 1, tzinfo=UTC)
    approved = await repo.set_variant_approval(
        db_session,
        variant,
        approval_status="approved",
        approved_by_id=approver,
        approval_note="lgtm",
        approved_at=when,
    )
    assert approved.approval_status == "approved" and approved.approved_by_id == approver
    assert approved.approval_note == "lgtm"

    await repo.delete_variant(db_session, variant)
    await db_session.commit()
    assert (await repo.get_variant(db_session, variant_id=variant.id, experiment_id=exp.id)) is None


@pytest.mark.asyncio
async def test_runs_lifecycle_and_isolation(db_session: AsyncSession) -> None:
    exp = await _experiment(db_session)
    variant = await _variant(db_session, exp.id)
    started = datetime(2026, 1, 1, tzinfo=UTC)
    run = await repo.create_experiment_run(
        db_session,
        experiment_id=exp.id,
        status="running",
        triggered_by_id=uuid4(),
        started_at=started,
    )
    vr = await repo.create_variant_run(
        db_session,
        experiment_run_id=run.id,
        variant_id=variant.id,
        evaluation_run_id=None,
        status="queued",
    )
    await db_session.commit()

    got = await repo.get_experiment_run(db_session, run_id=run.id, organization_id=ORG)
    assert got is not None and [v.id for v in got.variant_runs] == [vr.id]
    assert (
        await repo.get_experiment_run(db_session, run_id=run.id, organization_id=OTHER_ORG)
    ) is None

    runs = await repo.list_experiment_runs(db_session, experiment_id=exp.id, organization_id=ORG)
    assert [r.id for r in runs] == [run.id]
    assert (
        await repo.list_experiment_runs(db_session, experiment_id=exp.id, organization_id=OTHER_ORG)
    ) == []
    assert (
        await repo.count_experiment_runs(db_session, experiment_id=exp.id, organization_id=ORG) == 1
    )
    assert (
        await repo.count_experiment_runs(
            db_session, experiment_id=exp.id, organization_id=OTHER_ORG
        )
        == 0
    )

    done = datetime(2026, 1, 2, tzinfo=UTC)
    updated = await repo.update_experiment_run(
        db_session,
        run,
        status="completed",
        comparison_report={"winner": "A"},
        completed_at=done,
    )
    assert updated.status == "completed" and updated.comparison_report == {"winner": "A"}
    assert updated.completed_at is not None
    # Omitting completed_at keeps it; passing None explicitly clears it.
    await repo.update_experiment_run(db_session, run, status="failed")
    assert run.completed_at is not None
    await repo.update_experiment_run(db_session, run, completed_at=None)
    assert run.completed_at is None

    eval_id = uuid4()
    vr2 = await repo.update_variant_run(
        db_session,
        vr,
        status="failed",
        evaluation_run_id=eval_id,
        metrics_summary={"score": 0.5},
        error_detail="boom",
    )
    assert vr2.status == "failed" and vr2.evaluation_run_id == eval_id
    assert vr2.metrics_summary == {"score": 0.5} and vr2.error_detail == "boom"
    noop = await repo.update_variant_run(db_session, vr)
    assert noop.status == "failed" and noop.error_detail == "boom"
