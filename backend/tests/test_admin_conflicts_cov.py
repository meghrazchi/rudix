# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import DenyReason
from app.interfaces.http import admin_conflicts as ac
from app.models.authorization import AuthorizationConflict
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/permissions"


def test_principal_guards() -> None:
    good = uuid4()

    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="test")

    assert ac._org_id(principal(str(good), str(good))) == good
    for org, detail in ((None, "No active organization"), ("x", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            ac._org_id(principal(org, str(good)))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        ac._user_id(principal(str(good), "bad"))
    assert exc.value.status_code == 403


def test_parse_trace_variants() -> None:
    steps = ac._parse_trace(
        [
            "start",
            "rule1:allow",
            "rule2:deny(insufficient_role)",
            "rule3:pass",
            "rule4:pass(skip)",
            "rule5:other",
        ]
    )
    assert [(s.rule, s.outcome, s.detail) for s in steps] == [
        ("start", "pass", None),
        ("rule1", "allow", None),
        ("rule2", "deny", "insufficient_role"),
        ("rule3", "pass", None),
        ("rule4", "pass", "skip"),
        ("rule5", "pass", "other"),
    ]
    assert ac._sanitize_trace_text("raw context text") == "raw ctx text"


@pytest.mark.parametrize(
    ("reason", "needle"),
    [
        (DenyReason.insufficient_role, "role with sufficient permissions"),
        (DenyReason.explicit_resource_deny, "explicit deny"),
        (DenyReason.connector_acl_denied, "connector ACL"),
        (DenyReason.feature_not_entitled, "feature flags"),
        (DenyReason.collection_not_accessible, "collection"),
        (DenyReason.no_organization_context, "member of an organisation"),
        (DenyReason.tenant_boundary, "cross-tenant"),
        (DenyReason.system_deny, "Review the user's role"),
        (None, "Review the user's role"),
    ],
)
def test_remediation_for_each_deny_reason(reason: DenyReason | None, needle: str) -> None:
    advice = ac._remediation_from_decision(
        "deny", "rule", reason.value if reason else None, "document"
    )
    assert advice and any(needle in line for line in advice)
    assert ac._remediation_from_decision("allow", "rule", None, "document") == []


async def _conflict(db: AsyncSession, org_id: object, **kw: object) -> AuthorizationConflict:
    row = AuthorizationConflict(
        organization_id=org_id,
        subject_type="role",
        subject_value="member",
        resource_type="document",
        action="read_only",
        conflict_type="role_allow_resource_deny",
        severity=kw.pop("severity", "high"),
        status=kw.pop("status", "open"),
        detected_at=datetime.now(UTC),
        conflict_summary="Role allows but resource denies",
        conflict_context_json={},
    )
    db.add(row)
    await db.commit()
    return row


@pytest.mark.asyncio
async def test_list_get_and_update_conflicts(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, other_org, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    mine = await _conflict(db_session, org.id)
    await _conflict(db_session, org.id, severity="low", status="resolved")
    foreign = await _conflict(db_session, other_org.id)

    r = await cov_client.get(f"{BASE}/conflicts", headers=headers)
    assert r.status_code == 200
    assert r.json()["total"] == 2
    ids = {i["id"] for i in r.json()["items"]}
    assert str(foreign.id) not in ids

    r = await cov_client.get(f"{BASE}/conflicts", headers=headers, params={"severity": "blocking"})
    assert [i["id"] for i in r.json()["items"]] == [str(mine.id)]
    assert r.json()["items"][0]["severity"] == "blocking"
    r = await cov_client.get(f"{BASE}/conflicts", headers=headers, params={"status": "resolved"})
    assert r.json()["total"] == 1 and r.json()["items"][0]["severity"] == "info"
    r = await cov_client.get(
        f"{BASE}/conflicts", headers=headers, params={"page": 2, "page_size": 1}
    )
    assert r.json()["page"] == 2 and len(r.json()["items"]) == 1

    r = await cov_client.get(f"{BASE}/conflicts/{mine.id}", headers=headers)
    assert r.status_code == 200 and r.json()["remediation"]
    assert (
        await cov_client.get(f"{BASE}/conflicts/{mine.id}", headers=other_headers)
    ).status_code == 404
    assert (await cov_client.get(f"{BASE}/conflicts/bad", headers=headers)).status_code == 404
    assert (await cov_client.get(f"{BASE}/conflicts/{uuid4()}", headers=headers)).status_code == 404

    url = f"{BASE}/conflicts/{mine.id}/status"
    r = await cov_client.patch(url, headers=headers, json={"status": "investigating"})
    assert r.status_code == 200 and r.json()["status"] == "investigating"
    r = await cov_client.patch(
        url, headers=headers, json={"status": "resolved", "resolution_note": "fixed grant"}
    )
    assert r.status_code == 200
    assert r.json()["resolved_at"] is not None
    assert r.json()["context"]["resolution_note"] == "fixed grant"
    r = await cov_client.patch(url, headers=headers, json={"status": "dismissed"})
    assert r.status_code == 409 and "already resolved" in r.json()["detail"]
    assert (
        await cov_client.patch(url, headers=other_headers, json={"status": "dismissed"})
    ).status_code == 404
    assert (
        await cov_client.patch(
            f"{BASE}/conflicts/zzz/status", headers=headers, json={"status": "resolved"}
        )
    ).status_code == 404
    assert (
        await cov_client.patch(url, headers=headers, json={"status": "open"})
    ).status_code == 422

    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("permissions.conflict.status_updated") == 2


@pytest.mark.asyncio
async def test_scan_requires_configure_permission_and_audits(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.post(f"{BASE}/conflicts/scan", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["conflicts_detected"] >= 0
    assert r.json()["conflicts_created"] == 0
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "permissions.conflicts.scanned" in actions

    _, viewer_headers = await seed_user(db_session, org, OrganizationRole.viewer)
    assert (
        await cov_client.post(f"{BASE}/conflicts/scan", headers=viewer_headers)
    ).status_code == 403
    assert (await cov_client.get(f"{BASE}/conflicts", headers=viewer_headers)).status_code == 403


@pytest.mark.asyncio
async def test_explain_decision_validation_and_outcomes(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    viewer, _ = await seed_user(db_session, org, OrganizationRole.viewer)
    outsider, _, _ = await seed_principal(db_session, OrganizationRole.admin)
    url = f"{BASE}/explain-decision"

    def params(**kw: str) -> dict[str, str]:
        base = {"subject_user_id": str(user.id), "resource_type": "document", "action": "view"}
        return {**base, **kw}

    r = await cov_client.get(url, headers=headers, params=params())
    assert r.status_code == 200, r.text
    assert r.json()["decision"] in {"allow", "deny"}
    assert r.json()["subject_user_id"] == str(user.id)
    assert r.json()["trace"]

    r = await cov_client.get(
        url, headers=headers, params=params(subject_user_id=str(viewer.id), action="delete")
    )
    assert r.status_code == 200
    if r.json()["decision"] == "deny":
        assert r.json()["remediation"]
    else:
        assert r.json()["remediation"] == []

    r = await cov_client.get(url, headers=headers, params=params(resource_type="nope"))
    assert r.status_code == 422 and "Unknown resource_type" in r.json()["detail"]
    r = await cov_client.get(url, headers=headers, params=params(action="nope"))
    assert r.status_code == 422 and "Unknown action" in r.json()["detail"]
    r = await cov_client.get(url, headers=headers, params=params(subject_user_id="bad"))
    assert r.status_code == 422 and "valid UUID" in r.json()["detail"]
    r = await cov_client.get(url, headers=headers, params=params(subject_user_id=str(outsider.id)))
    assert r.status_code == 404
    assert "not a member" in r.json()["detail"]
