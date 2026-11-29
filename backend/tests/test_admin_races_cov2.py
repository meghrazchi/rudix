# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.troubleshooting_bundle_service import AccessDeniedError
from app.domains.memory.repositories.memory import OrgWorkflowRepository
from app.interfaces.http import admin_org_memory, admin_troubleshooting_bundle
from app.models.enums import OrganizationRole
from app.models.org_memory import OrgWorkflow

pytest_plugins = ["tests.cov_http3_support"]


@pytest.mark.asyncio
async def test_bundle_export_maps_access_denied_to_403(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)

    async def denied(*_a: Any, **_k: Any) -> Any:
        raise AccessDeniedError("You cannot export this resource")

    monkeypatch.setattr(admin_troubleshooting_bundle._bundle_svc, "build", denied)
    resp = await cov_client.post(
        "/api/v1/admin/troubleshooting-bundle/export",
        headers=headers,
        json={"source_type": "document", "source_id": str(uuid4())},
    )
    assert resp.status_code == 403
    assert resp.json()["detail"] == "You cannot export this resource"


@pytest.mark.asyncio
async def test_memory_admin_handles_workflows_removed_mid_request(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_memory", True)
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    wf = OrgWorkflow(organization_id=org.id, name="Racy")
    db_session.add(wf)
    await db_session.commit()
    base = "/api/v1/admin/memory/workflows"

    async def gone(*_a: Any, **_k: Any) -> None:
        return None

    async def archived(*_a: Any, **_k: Any) -> bool:
        return True

    with monkeypatch.context() as patch:
        patch.setattr(admin_org_memory._wf_svc, "admin_archive", archived)
        patch.setattr(OrgWorkflowRepository, "get", gone)
        archive = await cov_client.post(f"{base}/{wf.id}/archive", headers=headers)
    assert archive.status_code == 404
    assert archive.json()["detail"] == "Workflow not found after archive"

    async def not_deleted(*_a: Any, **_k: Any) -> bool:
        return False

    monkeypatch.setattr(admin_org_memory._wf_svc, "admin_delete", not_deleted)
    delete = await cov_client.delete(f"{base}/{wf.id}", headers=headers)
    assert delete.status_code == 404
    assert delete.json()["detail"] == "Workflow not found"


@pytest.mark.asyncio
async def test_connector_health_rejects_an_inverted_date_range(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.get(
        "/api/v1/admin/connectors/health",
        headers=headers,
        params={"from": str(date(2025, 3, 2)), "to": str(date(2025, 3, 1))},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"]
