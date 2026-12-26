# ruff: noqa: I001
"""Every AI Protect route, taken from the running app (1.9.0, R19-12).

A new route is covered as soon as it exists: it refuses strangers, callers without the
permission, and ids of another organization.
"""

from __future__ import annotations

from tests.cov_http3_support import seed_org, seed_user

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import app
from app.models.ai_content import ContentFinding
from app.models.ai_security import AiSecurityIssue, AiSecurityPolicy
from app.models.enums import OrganizationRole
from tests.ai_scan_support import make_detector, make_policy
from tests.ai_security_support import make_collection, make_document, make_label

pytest_plugins = ["tests.cov_http3_support"]
pytestmark = pytest.mark.isolation

PREFIXES = ("/ai-security", "/content-detectors", "/data-scan", "/data-scopes")
# Every member may know that AI activity is monitored.
FOR_EVERY_MEMBER = {("GET", "/api/v1/ai-security/notice")}
MAY_VIEW = {OrganizationRole.owner, OrganizationRole.admin, OrganizationRole.security_admin}
MAY_MANAGE = {OrganizationRole.owner, OrganizationRole.security_admin}


def _routes() -> list[tuple[str, str]]:
    return sorted(
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(tuple(f"/api/v1{prefix}" for prefix in PREFIXES))
        or path.endswith("/scope-labels")
        for method in operations
    )


ROUTES = _routes()
WITH_ID = [(method, path) for method, path in ROUTES if "{" in path]


def _url(path: str, ids: dict[str, Any] | None = None) -> str:
    for name in ("issue_id", "policy_id", "detector_id", "finding_id", "label_id", "collection_id"):
        path = path.replace(f"{{{name}}}", str((ids or {}).get(name, uuid4())))
    assert "{" not in path, path
    return path


def test_the_whole_area_is_found() -> None:
    assert len(ROUTES) == len(set(ROUTES)) >= 28, ROUTES
    assert len(WITH_ID) >= 12


@pytest.mark.parametrize(("method", "path"), ROUTES)
async def test_strangers_are_refused(cov_client: AsyncClient, method: str, path: str) -> None:
    assert (await cov_client.request(method, _url(path), json={})).status_code == 401


@pytest.mark.parametrize("role", list(OrganizationRole))
async def test_roles_reach_only_what_they_may(
    cov_client: AsyncClient, db_session: AsyncSession, role: OrganizationRole
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, role)
    await db_session.commit()
    for method, path in ROUTES:
        allowed = (
            (method, path) in FOR_EVERY_MEMBER
            or role in MAY_MANAGE
            or (method == "GET" and role in MAY_VIEW)
        )
        response = await cov_client.request(method, _url(path), headers=headers, json={})
        assert (response.status_code != 403) is allowed, (role, method, path, response.text)


async def _rows_of_another_organization(session: AsyncSession) -> dict[str, Any]:
    org = await seed_org(session)
    user, _ = await seed_user(session, org, OrganizationRole.owner)
    detector = await make_detector(session, org.id)
    scan_policy = await make_policy(session, org.id, [detector], "warn")
    document = await make_document(session, org, user)
    label = await make_label(session, org, "acme")
    collection = await make_collection(session, org, user)
    now = datetime.now(UTC)
    issue = AiSecurityIssue(
        organization_id=org.id,
        policy_version=1,
        detector="broad_sharing",
        threat_type="broad_sharing",
        severity="high",
        status="open",
        correlation_key=f"session:{uuid4()}",
        title="Hidden",
        first_seen_at=now,
        last_seen_at=now,
        last_event_sequence=1,
    )
    policy = AiSecurityPolicy(
        organization_id=org.id,
        name="Hidden",
        detector="broad_sharing",
        severity="high",
        thresholds={},
        applies_to="all",
        action="record",
    )
    finding = ContentFinding(
        organization_id=org.id,
        document_id=document.id,
        detector_id=detector.id,
        detector_version=1,
        match_count=1,
        confidence="high",
        locations=[],
        status="open",
        first_seen_at=now,
        last_seen_at=now,
    )
    session.add_all([issue, policy, finding])
    await session.commit()
    return {
        "issue_id": issue.id,
        "detector_id": detector.id,
        "finding_id": finding.id,
        "label_id": label.id,
        "collection_id": collection.id,
        "/ai-security": policy.id,
        "/data-scan": scan_policy.id,
    }


VALID_BODIES: dict[tuple[str, str], dict[str, Any]] = {
    ("PATCH", "/ai-security/issues/{issue_id}"): {"status": "resolved"},
    ("POST", "/ai-security/issues/{issue_id}/notes"): {"body": "note"},
    ("PUT", "/ai-security/policies/{policy_id}"): {
        "name": "Mine",
        "enabled": True,
        "severity": "low",
        "thresholds": {},
        "applies_to": "all",
        "action": "record",
        "version": 1,
    },
    ("PUT", "/content-detectors/{detector_id}"): {
        "name": "Mine",
        "config": {},
        "enabled": True,
        "blocks_answers": False,
        "version": 1,
    },
    ("POST", "/content-detectors/{detector_id}/test"): {"text": "Hello"},
    ("PATCH", "/data-scan/findings/{finding_id}"): {"status": "accepted"},
    ("PUT", "/data-scopes/{label_id}"): {"display_name": "Mine", "is_active": True},
    ("PUT", "/collections/{collection_id}/scope-labels"): {"label_ids": []},
}


async def test_ids_of_another_organization_do_not_exist(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    theirs = await _rows_of_another_organization(db_session)
    mine = await seed_org(db_session)
    _, headers = await seed_user(db_session, mine, OrganizationRole.owner)
    own_detector = await make_detector(db_session, mine.id)
    await db_session.commit()
    bodies = {
        **VALID_BODIES,
        ("PUT", "/data-scan/policies/{policy_id}"): {
            "name": "Mine",
            "enabled": True,
            "detector_ids": [str(own_detector.id)],
            "scope": "all",
            "action": "warn",
            "min_findings": 1,
            "min_confidence": "medium",
            "version": 1,
        },
    }
    for method, path in WITH_ID:
        short = path.removeprefix("/api/v1")
        ids = {**theirs, "policy_id": theirs.get("/" + short.split("/")[1])}
        # A new route needs a body here, so that it is refused for the id, not for the body.
        body = None if method == "GET" else bodies[(method, short)]
        response = await cov_client.request(method, _url(path, ids), headers=headers, json=body)
        assert response.status_code == 404, (method, path, response.status_code, response.text)
        assert "Hidden" not in response.text
