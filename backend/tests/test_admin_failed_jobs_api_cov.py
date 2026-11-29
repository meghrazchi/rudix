"""Extra HTTP coverage for /admin/failed-jobs: filters, retry dispatch, 404/409 paths."""

from __future__ import annotations

from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.interfaces.http import failed_jobs
from app.models.enums import OrganizationRole
from tests import test_admin_failed_jobs_api as base

admin_client = base.admin_client
BASE = "/api/v1/admin/failed-jobs"


async def _admin(db):
    user, org = await base._seed_principal(db, role=OrganizationRole.admin)
    token = create_app_access_token(
        user_id=str(user.id), organization_id=str(org.id), role=OrganizationRole.admin.value
    )
    return org, base._auth_headers(token=token, organization_id=str(org.id))


@pytest.fixture
def sent_tasks(monkeypatch):
    sent: list[dict] = []

    def _send_task(name, kwargs=None, queue=None, **_):
        sent.append({"name": name, "kwargs": kwargs, "queue": queue})

    monkeypatch.setattr(failed_jobs.celery_app, "send_task", _send_task)
    return sent


@pytest.mark.asyncio
async def test_list_filters_and_pagination(admin_client, db_session):
    org, h = await _admin(db_session)
    await base._seed_failed_job(db_session, organization_id=org.id, job_type="extraction")
    await base._seed_failed_job(
        db_session, organization_id=org.id, job_type="embedding", queue_name="embeddings"
    )
    await base._seed_failed_job(
        db_session, organization_id=org.id, job_type="embedding", is_retryable=False
    )
    await base._seed_failed_job(db_session, organization_id=org.id, status="resolved")

    by_type = await admin_client.get(BASE, headers=h, params={"job_type": "embedding"})
    assert by_type.json()["total"] == 2
    by_status = await admin_client.get(BASE, headers=h, params={"status": "resolved"})
    assert by_status.json()["total"] == 1
    by_queue = await admin_client.get(BASE, headers=h, params={"queue_name": "embeddings"})
    assert by_queue.json()["total"] == 1
    retryable = await admin_client.get(BASE, headers=h, params={"retryable_only": "true"})
    assert retryable.json()["total"] == 3
    assert all(i["is_retryable"] for i in retryable.json()["items"])

    page2 = await admin_client.get(BASE, headers=h, params={"page": 2, "page_size": 3})
    assert page2.json()["page"] == 2 and page2.json()["page_size"] == 3
    assert page2.json()["total"] == 4
    assert len(page2.json()["items"]) == 1


@pytest.mark.asyncio
async def test_retry_dispatch_kwargs_per_entity_type(admin_client, db_session, sent_tasks):
    org, h = await _admin(db_session)
    doc_job = await base._seed_failed_job(db_session, organization_id=org.id)
    eval_job = await base._seed_failed_job(
        db_session, organization_id=org.id, task_name="evaluations.run"
    )
    eval_job.entity_type = "evaluation_run"
    other_job = await base._seed_failed_job(
        db_session, organization_id=org.id, task_name="misc.task"
    )
    other_job.entity_type = "other"
    await db_session.commit()

    r = await admin_client.post(f"{BASE}/{doc_job.id}/retry", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "retrying"
    r = await admin_client.post(f"{BASE}/{eval_job.id}/retry", headers=h)
    assert r.status_code == 200
    r = await admin_client.post(f"{BASE}/{other_job.id}/retry", headers=h)
    assert r.status_code == 200

    by_task = {s["name"]: s["kwargs"] for s in sent_tasks}
    assert by_task["documents.process"]["document_id"] == str(doc_job.entity_id)
    assert by_task["documents.process"]["organization_id"] == str(org.id)
    assert by_task["evaluations.run"]["evaluation_run_id"] == str(eval_job.entity_id)
    assert "document_id" not in by_task["evaluations.run"]
    assert set(by_task["misc.task"]) == {"organization_id", "job_id"}

    detail = await admin_client.get(f"{BASE}/{doc_job.id}", headers=h)
    assert [a["action"] for a in detail.json()["audit_log"]] == ["retry"]


@pytest.mark.asyncio
async def test_retry_conflicts_and_not_found(admin_client, db_session, sent_tasks):
    org, h = await _admin(db_session)
    resolved = await base._seed_failed_job(db_session, organization_id=org.id, status="resolved")
    unsafe = await base._seed_failed_job(db_session, organization_id=org.id, is_retryable=False)

    r = await admin_client.post(f"{BASE}/{resolved.id}/retry", headers=h)
    assert r.status_code == 409 and "resolved" in r.json()["detail"]
    r = await admin_client.post(f"{BASE}/{unsafe.id}/retry", headers=h)
    assert r.status_code == 409 and "non-retryable" in r.json()["detail"]
    assert sent_tasks == []

    for suffix in ("retry", "cancel", "resolve"):
        r = await admin_client.post(f"{BASE}/{uuid4()}/{suffix}", headers=h)
        assert r.status_code == 404 and r.json()["detail"] == "Job not found"
    r = await admin_client.get(f"{BASE}/{uuid4()}", headers=h)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_bulk_retry_reports_skip_reasons(admin_client, db_session, sent_tasks):
    org, h = await _admin(db_session)
    ok = await base._seed_failed_job(db_session, organization_id=org.id)
    resolved = await base._seed_failed_job(db_session, organization_id=org.id, status="resolved")
    unsafe = await base._seed_failed_job(db_session, organization_id=org.id, is_retryable=False)
    _, foreign_org_headers = await _admin(db_session)
    ghost = uuid4()

    r = await admin_client.post(
        f"{BASE}/bulk-retry",
        headers=h,
        json={"job_ids": [str(ok.id), str(resolved.id), str(unsafe.id), str(ghost)]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["queued"] == [str(ok.id)]
    assert set(body["skipped"]) == {str(resolved.id), str(unsafe.id), str(ghost)}
    assert body["skip_reasons"] == {
        str(resolved.id): "status_resolved",
        str(unsafe.id): "non_retryable",
        str(ghost): "not_found",
    }
    assert len(sent_tasks) == 1

    # another organization cannot retry these jobs: they are reported as not found
    r = await admin_client.post(
        f"{BASE}/bulk-retry", headers=foreign_org_headers, json={"job_ids": [str(unsafe.id)]}
    )
    assert r.json()["skip_reasons"] == {str(unsafe.id): "not_found"}


@pytest.mark.asyncio
async def test_cancel_and_resolve_state_machine(admin_client, db_session):
    org, h = await _admin(db_session)
    job = await base._seed_failed_job(db_session, organization_id=org.id)

    cancelled = await admin_client.post(f"{BASE}/{job.id}/cancel", headers=h)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["resolved_at"] is not None
    again = await admin_client.post(f"{BASE}/{job.id}/cancel", headers=h)
    assert again.status_code == 409
    assert again.json()["detail"] == "Job is already in terminal status 'cancelled'."

    other = await base._seed_failed_job(db_session, organization_id=org.id)
    resolved = await admin_client.post(f"{BASE}/{other.id}/resolve", headers=h)
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    twice = await admin_client.post(f"{BASE}/{other.id}/resolve", headers=h)
    assert twice.status_code == 409 and twice.json()["detail"] == "Job is already resolved."

    detail = await admin_client.get(f"{BASE}/{other.id}", headers=h)
    assert [a["action"] for a in detail.json()["audit_log"]] == ["mark_resolved"]


@pytest.mark.asyncio
async def test_member_forbidden(admin_client, db_session):
    user, org = await base._seed_principal(db_session, role=OrganizationRole.member)
    token = create_app_access_token(
        user_id=str(user.id), organization_id=str(org.id), role=OrganizationRole.member.value
    )
    h = base._auth_headers(token=token, organization_id=str(org.id))
    assert (await admin_client.get(BASE, headers=h)).status_code == 403
    assert (
        await admin_client.post(f"{BASE}/bulk-retry", headers=h, json={"job_ids": [str(uuid4())]})
    ).status_code == 403
