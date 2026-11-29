"""Extra HTTP coverage for status/incident routes: filters, banner, updates, notes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.models.enums import OrganizationRole
from tests import test_admin_status_f158 as base

admin_client = base.admin_client
STATUS = "/api/v1/admin/status"
BANNER = "/api/v1/status/banner"
INCIDENTS = "/api/v1/admin/incidents"


async def _admin(db, role=OrganizationRole.admin):
    user, org = await base._seed_principal(db, role=role)
    token = create_app_access_token(
        user_id=str(user.id), organization_id=str(org.id), role=role.value
    )
    return org, base._auth_headers(token=token, organization_id=str(org.id))


@pytest.mark.asyncio
async def test_snapshot_splits_maintenance_and_counts_failed_jobs(admin_client, db_session):
    from tests.test_admin_failed_jobs_api import _seed_failed_job

    org, h = await _admin(db_session)
    await base._seed_incident(db_session, organization_id=org.id, title="API down", severity="high")
    await base._seed_incident(
        db_session, organization_id=org.id, title="Maintenance window", severity="low"
    )
    await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Old one",
        status="resolved",
        resolved_at=datetime.now(UTC) - timedelta(hours=2),
    )
    await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Ancient",
        status="resolved",
        resolved_at=datetime.now(UTC) - timedelta(days=30),
    )
    await _seed_failed_job(db_session, organization_id=org.id)
    await _seed_failed_job(db_session, organization_id=org.id, status="resolved")

    r = await admin_client.get(STATUS, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["title"] for i in body["active_incidents"]] == ["API down"]
    assert [i["title"] for i in body["recently_resolved"]] == ["Old one"]
    assert body["open_failed_job_count"] == 1
    assert body["banner"]["has_active_incident"] is True
    assert body["banner"]["has_active_maintenance"] is True
    assert body["banner"]["active_incident_count"] == 1
    assert body["banner"]["highest_severity"] == "high"
    # maintenance message wins the banner text
    assert body["banner"]["banner_message"] == "Something is broken."


@pytest.mark.asyncio
async def test_banner_hides_private_incidents_and_prefers_maintenance(admin_client, db_session):
    org, h = await _admin(db_session)
    _member_org, member_h = await _admin(db_session, OrganizationRole.member)
    await base._seed_incident(db_session, organization_id=org.id, title="Private", is_public=False)

    empty = await admin_client.get(BANNER, headers=h)
    assert empty.status_code == 200
    assert empty.json()["has_active_incident"] is False
    assert empty.json()["banner_message"] is None
    assert empty.json()["highest_severity"] is None

    await base._seed_incident(
        db_session,
        organization_id=org.id,
        title="Public issue",
        is_public=True,
        severity="critical",
    )
    await base._seed_incident(
        db_session, organization_id=org.id, title="Maintenance tonight", is_public=True
    )
    shown = await admin_client.get(BANNER, headers=h)
    assert shown.json()["active_incident_count"] == 1
    assert shown.json()["has_active_maintenance"] is True
    assert shown.json()["highest_severity"] == "critical"

    # a plain member of another organization sees nothing from this org
    other = await admin_client.get(BANNER, headers=member_h)
    assert other.status_code == 200
    assert other.json()["has_active_incident"] is False


@pytest.mark.asyncio
async def test_list_incident_filters(admin_client, db_session):
    org, h = await _admin(db_session)
    await base._seed_incident(
        db_session, organization_id=org.id, status="investigating", severity="high"
    )
    await base._seed_incident(
        db_session, organization_id=org.id, status="monitoring", severity="low"
    )
    await base._seed_incident(
        db_session,
        organization_id=org.id,
        status="resolved",
        severity="high",
        resolved_at=datetime.now(UTC),
    )

    by_status = await admin_client.get(INCIDENTS, headers=h, params={"status": "resolved"})
    assert by_status.json()["total"] == 1
    by_severity = await admin_client.get(INCIDENTS, headers=h, params={"severity": "high"})
    assert by_severity.json()["total"] == 2
    active = await admin_client.get(
        INCIDENTS, headers=h, params={"active_only": "true", "status": "resolved"}
    )
    # active_only takes precedence over the status filter
    assert active.json()["total"] == 2
    paged = await admin_client.get(INCIDENTS, headers=h, params={"page": 2, "page_size": 2})
    assert paged.json()["page"] == 2
    assert len(paged.json()["items"]) == 1


@pytest.mark.asyncio
async def test_update_incident_fields_and_resolution(admin_client, db_session):
    org, h = await _admin(db_session)
    incident = await base._seed_incident(db_session, organization_id=org.id)
    url = f"{INCIDENTS}/{incident.id}"

    r = await admin_client.patch(
        url,
        headers=h,
        json={
            "title": "Renamed",
            "severity": "critical",
            "affected_services": ["api"],
            "message": "Updated text",
            "is_public": True,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Renamed"
    assert body["severity"] == "critical"
    assert body["affected_services"] == ["api"]
    assert body["message"] == "Updated text"
    assert body["is_public"] is True
    assert body["notes"] == []  # no status change, so no audit note

    explicit = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    r = await admin_client.patch(
        url, headers=h, json={"status": "resolved", "resolved_at": explicit.isoformat()}
    )
    assert r.status_code == 200
    assert r.json()["status"] == "resolved"
    assert r.json()["resolved_at"].startswith("2026-01-02T03:04")
    assert len(r.json()["notes"]) == 1
    assert r.json()["notes"][0]["status_change"] == "resolved"

    r = await admin_client.patch(url, headers=h, json={"status": "bogus"})
    assert r.status_code == 422

    r = await admin_client.patch(f"{INCIDENTS}/{uuid4()}", headers=h, json={"title": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "Incident not found"


@pytest.mark.asyncio
async def test_notes_and_isolation(admin_client, db_session):
    org, h = await _admin(db_session)
    incident = await base._seed_incident(db_session, organization_id=org.id)
    url = f"{INCIDENTS}/{incident.id}/notes"

    r = await admin_client.post(url, headers=h, json={"note": "Looking into it"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "investigating"
    assert [n["note"] for n in r.json()["notes"]] == ["Looking into it"]

    r = await admin_client.post(url, headers=h, json={"note": "Fixed", "status_change": "resolved"})
    assert r.json()["status"] == "resolved"
    assert r.json()["resolved_at"] is not None
    assert len(r.json()["notes"]) == 2

    r = await admin_client.post(f"{INCIDENTS}/{uuid4()}/notes", headers=h, json={"note": "x"})
    assert r.status_code == 404
    assert (await admin_client.post(url, headers=h, json={"note": ""})).status_code == 422

    _, other_h = await _admin(db_session)
    assert (
        await admin_client.get(f"{INCIDENTS}/{incident.id}", headers=other_h)
    ).status_code == 404
    assert (
        await admin_client.patch(f"{INCIDENTS}/{incident.id}", headers=other_h, json={"title": "x"})
    ).status_code == 404
    assert (await admin_client.post(url, headers=other_h, json={"note": "x"})).status_code == 404
