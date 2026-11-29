# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.org_memory import OrgWorkflow
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/memory/workflows"


@pytest.fixture(autouse=True)
def _enable_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_memory", True)


async def _wf(db: AsyncSession, org_id: object, name: str, **kw: object) -> OrgWorkflow:
    wf = OrgWorkflow(organization_id=org_id, name=name, **kw)
    db.add(wf)
    await db.commit()
    return wf


@pytest.mark.asyncio
async def test_list_filters_and_org_scoping(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, other_org, _ = await seed_principal(db_session, OrganizationRole.admin)
    await _wf(db_session, org.id, "Onboarding checklist", workflow_type="custom")
    await _wf(
        db_session,
        org.id,
        "Quarterly report",
        workflow_type="contract_review",
        status="archived",
        description="finance steps",
    )
    await _wf(db_session, other_org.id, "Foreign workflow")

    r = await cov_client.get(BASE, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert {i["name"] for i in body["items"]} == {"Onboarding checklist", "Quarterly report"}
    assert all(i["organization_id"] == str(org.id) for i in body["items"])

    r = await cov_client.get(BASE, headers=headers, params={"status": "archived"})
    assert [i["name"] for i in r.json()["items"]] == ["Quarterly report"]
    r = await cov_client.get(BASE, headers=headers, params={"workflow_type": "custom"})
    assert [i["name"] for i in r.json()["items"]] == ["Onboarding checklist"]
    r = await cov_client.get(BASE, headers=headers, params={"query": "finance"})
    assert [i["name"] for i in r.json()["items"]] == ["Quarterly report"]
    r = await cov_client.get(BASE, headers=headers, params={"limit": 1, "offset": 1})
    assert r.json()["limit"] == 1 and r.json()["offset"] == 1
    assert len(r.json()["items"]) == 1 and r.json()["total"] == 2
    assert (await cov_client.get(BASE, headers=headers, params={"limit": 0})).status_code == 422


@pytest.mark.asyncio
async def test_feature_flag_and_role_gate(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.get(BASE, headers=member_headers)).status_code == 403

    monkeypatch.setattr(settings, "feature_enable_org_memory", False)
    wf_id = str(uuid4())
    for method, url in (
        ("get", BASE),
        ("post", f"{BASE}/{wf_id}/archive"),
        ("delete", f"{BASE}/{wf_id}"),
    ):
        r = await getattr(cov_client, method)(url, headers=headers)
        assert r.status_code == 403, url
        assert "not enabled" in r.json()["detail"]


@pytest.mark.asyncio
async def test_archive_workflow_audits_and_hides_cross_org(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    wf = await _wf(db_session, org.id, "To archive")

    r = await cov_client.post(f"{BASE}/{wf.id}/archive", headers=headers)
    assert r.status_code == 200
    assert r.json()["workflow_id"] == str(wf.id)
    assert r.json()["status"] == "archived"
    row = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "org_workflow.archived"))
    ).scalar_one()
    assert row.user_id == user.id
    assert row.metadata_json["name"] == "To archive"

    assert (await cov_client.post(f"{BASE}/{uuid4()}/archive", headers=headers)).status_code == 404
    assert (await cov_client.post(f"{BASE}/not-a-uuid/archive", headers=headers)).status_code == 404

    _, _, other_headers = await seed_principal(db_session, OrganizationRole.owner)
    assert (
        await cov_client.post(f"{BASE}/{wf.id}/archive", headers=other_headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_delete_workflow(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    wf = await _wf(db_session, org.id, "Doomed")
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)

    assert (await cov_client.delete(f"{BASE}/{wf.id}", headers=other_headers)).status_code == 404
    assert (await cov_client.delete(f"{BASE}/{wf.id}", headers=headers)).status_code == 204
    assert (await cov_client.delete(f"{BASE}/{wf.id}", headers=headers)).status_code == 404
    assert (await cov_client.delete(f"{BASE}/bad-id", headers=headers)).status_code == 404
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("org_workflow.deleted") == 1
    assert (await cov_client.get(BASE, headers=headers)).json()["total"] == 0
