"""Application edges of the apply job: default env, worker task, slugs, failure notes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import import_apply as ia
from app.application.portability import import_apply_env as env_module
from app.domains.portability.services.apply.options import PARAMETERS_KEY
from app.domains.portability.services.apply.progress import ApplyState
from app.models.organization import Organization
from app.workers import portability_import_tasks as tasks
from tests.portability_apply_scenario import build
from tests.portability_archive_support import PASSPHRASE
from tests.portability_export_support import World

pytest_plugins = ["tests.portability_apply_scenario"]


async def test_slug_falls_back_when_both_candidates_are_taken(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    target.add_all([Organization(name="x", slug="want"), Organization(name="y", slug="alt")])
    await target.commit()
    plan = SimpleNamespace(
        organization=SimpleNamespace(slug="want", suggested_slug="alt", name="Named")
    )
    new = uuid4()
    await ia._create_organization(sc.env(), new, plan, {})  # type: ignore[arg-type]
    rows = await sc.rows("organizations", id=new)
    assert rows[0]["slug"].startswith("want-") and rows[0]["name"] == "Named"
    plan.organization.suggested_slug = None
    other = uuid4()
    await ia._create_organization(sc.env(), other, plan, {})  # type: ignore[arg-type]
    assert (await sc.rows("organizations", id=other))[0]["slug"].startswith("want-")
    free = uuid4()
    plan.organization.slug = "fresh-slug"
    await ia._create_organization(sc.env(), free, plan, {})  # type: ignore[arg-type]
    assert (await sc.rows("organizations", id=free))[0]["slug"] == "fresh-slug"


async def test_invalid_apply_options_skip_the_job(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    job = await sc.job()
    job.parameters_json = {PARAMETERS_KEY: {"mapping": "nope"}}
    await target.commit()
    assert await sc.apply() == "skipped"


async def test_fail_update_errors_are_swallowed() -> None:
    class Broken:
        async def update(self, **kwargs: Any) -> None:
            raise RuntimeError("down")

    state = ApplyState()
    assert await ia._fail(SimpleNamespace(), Broken(), state, None, "m", "failed") == "failed"  # type: ignore[arg-type]


async def test_default_env_is_used_when_none_is_given(
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
    world: World,
    target: AsyncSession,
) -> None:
    sc = await build(db_session, world, target, extras=False)
    monkeypatch.setattr(env_module, "default_env", lambda: sc.env(bypass_check=None))
    monkeypatch.setattr(
        "app.application.portability.import_validate.maintenance_bypasses_rls", lambda: True
    )
    await ia.fail_unopened_apply(sc.operator, sc.job_id)
    assert (await sc.job()).error_message == ia.MESSAGE_ENVELOPE
    outcome = await ia.run_apply_job(
        organization_id=sc.operator, job_id=sc.job_id, passphrase=PASSPHRASE
    )
    assert outcome == "completed"
    with pytest.raises(Exception, match="no imported organization"):
        await ia.rollback_import(SimpleNamespace(target_organization_id=None))  # type: ignore[arg-type]
    done = await sc.job()
    with pytest.raises(Exception, match="failed import"):
        await ia.rollback_import(done)


def test_default_env_builds_real_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.clients.object_storage_client.get_object_storage_client", lambda: object()
    )
    monkeypatch.setattr("app.domains.portability.services.export.graph.graph_driver", lambda: None)
    env = env_module.default_env()
    assert env.graph_driver is None and env.bucket


async def test_backend_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients import qdrant_client as qc
    from app.domains.documents.services import qdrant_service
    from app.domains.vector_index.services import generation_service, org_index_service

    calls: list[Any] = []

    class Client:
        def upsert(self, **kwargs: Any) -> Any:
            calls.append(kwargs)

            async def done() -> None:
                return None

            return done()

    monkeypatch.setattr(qc, "injected_sync_client", lambda: Client())
    await env_module._upsert("c", [1])
    assert calls[0]["collection_name"] == "c"
    monkeypatch.setattr(qc, "injected_sync_client", lambda: SimpleNamespace(upsert=lambda **k: 1))
    await env_module._upsert("c", [1])

    target = SimpleNamespace(collection_name="w")

    async def none_targets(org: Any) -> None:
        return None

    async def generation_targets() -> list[Any]:
        return [target]

    monkeypatch.setattr(org_index_service, "write_targets", none_targets)
    monkeypatch.setattr(generation_service, "resolve_write_targets", generation_targets)
    assert await env_module._write_collections(uuid4()) == ["w"]

    async def own(org: Any) -> list[str]:
        return ["a", "b"]

    async def generation_delete() -> list[str]:
        return ["b", "g"]

    monkeypatch.setattr(org_index_service, "delete_collections", own)
    monkeypatch.setattr(generation_service, "resolve_delete_collections", generation_delete)
    assert await env_module._purge_collections(uuid4()) == ["b", "g", "a"]

    async def delete(self: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(qdrant_service.QdrantService, "delete_organization_points", delete)
    await env_module._delete_points("c", uuid4())
    assert calls[-1]["collection_name"] == "c"


async def test_worker_apply_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.export.passphrase import seal_passphrase

    org, job = uuid4(), uuid4()
    seen: list[Any] = []

    async def fake_run(**kwargs: Any) -> str:
        seen.append(kwargs)
        return "completed"

    async def fake_fail(*args: Any) -> None:
        seen.append(args)

    monkeypatch.setattr(ia, "run_apply_job", fake_run)
    monkeypatch.setattr(ia, "fail_unopened_apply", fake_fail)
    assert await tasks._apply_async(str(org), str(job), seal_passphrase(PASSPHRASE)) == "completed"
    assert seen[0]["passphrase"] == PASSPHRASE
    assert await tasks._apply_async(str(org), str(job), "garbage") == "failed"
    assert seen[1] == (org, job)


def test_worker_apply_task_retry_and_enqueue(monkeypatch: pytest.MonkeyPatch) -> None:
    async def busy(*args: Any) -> str:
        return "busy"

    async def done(*args: Any) -> str:
        return "completed"

    def fake_retry(**kwargs: Any) -> Exception:
        return RuntimeError("retry")

    monkeypatch.setattr(tasks, "_apply_async", busy)
    monkeypatch.setattr(tasks.run_import_apply, "retry", fake_retry)
    with pytest.raises(RuntimeError, match="retry"):
        tasks.run_import_apply.run(organization_id="o", job_id="j", passphrase_envelope="e")
    monkeypatch.setattr(tasks, "_apply_async", done)
    assert (
        tasks.run_import_apply.run(organization_id="o", job_id="j", passphrase_envelope="e")
        == "completed"
    )
    sent: dict[str, Any] = {}
    monkeypatch.setattr(tasks.run_import_apply, "apply_async", lambda **kw: sent.update(kw))
    tasks.enqueue_import_apply(organization_id=uuid4(), job_id=uuid4(), passphrase=PASSPHRASE)
    assert sent["kwargs"]["passphrase_envelope"]


async def test_a_failed_report_is_never_applied(
    db_session: AsyncSession, world: World, target: AsyncSession
) -> None:
    sc = await build(db_session, world, target, extras=False)
    job = await sc.job()
    job.plan_json = {**job.plan_json, "ok": False}
    await target.commit()
    assert await sc.apply() == "skipped"
