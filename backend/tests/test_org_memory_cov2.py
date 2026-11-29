# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.org_memory import OrgWorkflow

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/memory"


@pytest.fixture(autouse=True)
def _enable_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_memory", True)


@pytest.mark.asyncio
async def test_create_workflow_rejects_malformed_knowledge_card_id(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.post(
        f"{BASE}/workflows",
        headers=headers,
        json={"name": "WF", "verified_knowledge_card_id": "not-a-uuid"},
    )
    assert resp.status_code == 422
    assert "badly formed" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_update_workflow_errors_and_member_cannot_edit_foreign_workflow(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org, admin_headers = await seed_principal(db_session, OrganizationRole.admin)
    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    wf = OrgWorkflow(organization_id=org.id, name="Admin wf", created_by_id=admin.id)
    archived = OrgWorkflow(
        organization_id=org.id, name="Old", created_by_id=admin.id, status="archived"
    )
    db_session.add_all([wf, archived])
    await db_session.commit()

    forbidden = await cov_client.patch(
        f"{BASE}/workflows/{wf.id}", headers=member_headers, json={"description": "hijack"}
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"] == "Only the workflow creator or an admin can update it"

    conflict = await cov_client.patch(
        f"{BASE}/workflows/{archived.id}", headers=admin_headers, json={"description": "x"}
    )
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "Cannot edit an archived workflow"

    missing = await cov_client.patch(
        f"{BASE}/workflows/{uuid4()}", headers=admin_headers, json={"description": "x"}
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Workflow not found"


@pytest.mark.asyncio
async def test_increment_use_unknown_or_foreign_workflow_is_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, other_org, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    wf = OrgWorkflow(organization_id=org.id, name="Mine")
    db_session.add(wf)
    await db_session.commit()

    assert (
        await cov_client.post(f"{BASE}/workflows/{uuid4()}/increment-use", headers=headers)
    ).status_code == 404
    foreign = await cov_client.post(
        f"{BASE}/workflows/{wf.id}/increment-use", headers=other_headers
    )
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Workflow not found"
    assert other_org.id != org.id


@pytest.mark.asyncio
async def test_preferences_validation_and_delete_without_row(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    gone = await cov_client.delete(f"{BASE}/preferences", headers=headers)
    assert gone.status_code == 404
    assert gone.json()["detail"] == "No preferences found"

    bad = await cov_client.put(
        f"{BASE}/preferences", headers=headers, json={"rag_profile_id": "not-a-uuid"}
    )
    assert bad.status_code == 422
    assert "badly formed" in bad.json()["detail"]
