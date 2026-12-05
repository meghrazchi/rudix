"""The opt-in ``evaluations:manage`` token scope (CI evaluation bootstrap).

``ci/scripts/eval_bootstrap.py`` keeps a managed evaluation set and quality gate in step
with ``ci/eval/`` through these routes, with a ``svc_`` token holding the scope:

  GET/POST          /evaluation-sets
  PATCH             /evaluation-sets/{id}
  POST              /evaluation-sets/{id}/publish
  GET/POST          /evaluation-sets/{id}/questions
  PATCH/DELETE      /evaluation-sets/{id}/questions/{question_id}
  GET/POST          /quality-gates
  GET               /quality-gates/{id}

Covers the success path (audit rows name the credential, never a ``users.id``), the
missing scope, cross-organisation isolation, routes that stay human-only, and that the
role checks for people are unchanged.

Run:
    pytest tests/test_evaluations_manage_scope.py -v
"""

from __future__ import annotations

import os
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from test_quality_gate_service_account import (
    _make_admin,
    _svc_headers,
    _user_headers,
    client,  # noqa: F401  (fixture)
)

from app.domains.api_keys.services.api_keys_service import (
    EVALUATIONS_MANAGE_PERMISSION,
    SCOPE_TO_PERMISSIONS,
    ApiKeysService,
)
from app.domains.api_keys.services.scope_grants import SCOPE_GRANT_DENIED_DETAIL
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.quality_gates.repositories.quality_gates import (
    QualityGateRepository,
)
from app.models.enums import OrganizationRole
from app.models.evaluation import (
    EvaluationDatasetVersion,
    EvaluationQuestion,
    EvaluationSet,
)
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.permissions import PermissionType
from app.models.quality_gate import QualityGate
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = pytest.mark.asyncio

MANAGE = "evaluations:manage"
_THRESHOLDS = {"retrieval_hit_rate_min": 0.8, "faithfulness_score_min": 0.8}
_NOT_A_SET = "00000000-0000-0000-0000-000000000001"


async def _seed_set_with_question(
    db_session: AsyncSession, org: Organization
) -> tuple[EvaluationSet, EvaluationQuestion]:
    repo = EvaluationRepository()
    evset = await repo.create_evaluation_set(
        db_session, organization_id=org.id, name=f"Set-{uuid4().hex[:6]}"
    )
    question = await repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="What is the refund window?",
        expected_answer="30 days",
        metadata={"tags": []},
    )
    await db_session.commit()
    return evset, question


async def _seed_gate(db_session: AsyncSession, org: Organization, admin: User) -> QualityGate:
    gate = await QualityGateRepository().create_gate(
        db_session,
        organization_id=org.id,
        name="Managed gate",
        description=None,
        thresholds=_THRESHOLDS,
        baseline_evaluation_run_id=None,
        baseline_safety_run_id=None,
        created_by_id=admin.id,
    )
    await db_session.commit()
    return gate


async def _audit(db_session: AsyncSession, org: Organization, action: str) -> AuditLog:
    return (
        await db_session.execute(
            select(AuditLog).where(AuditLog.organization_id == org.id, AuditLog.action == action)
        )
    ).scalar_one()


def _assert_service_account_actor(audit: AuditLog) -> None:
    assert audit.user_id is None
    assert audit.metadata_json["actor_type"] == "service_account"
    assert audit.metadata_json["service_account_id"]
    assert "raw_token" not in audit.metadata_json


# ---------------------------------------------------------------------------
# Scope registration
# ---------------------------------------------------------------------------


async def test_scope_grants_only_the_manage_permission() -> None:
    assert SCOPE_TO_PERMISSIONS[MANAGE] == frozenset({PermissionType.evaluations_manage})
    assert EVALUATIONS_MANAGE_PERMISSION == "evaluations:manage"
    # Opt-in: no other scope grants it.
    for scope, permissions in SCOPE_TO_PERMISSIONS.items():
        if scope != MANAGE:
            assert EVALUATIONS_MANAGE_PERMISSION not in permissions, scope
    assert ApiKeysService.scopes_to_permissions(["evaluations:run", "quality_gates:run"]) == (
        frozenset(
            {
                PermissionType.evaluations_view,
                PermissionType.evaluations_create,
                PermissionType.evaluations_run,
                "quality_gates:run",
            }
        )
    )


async def test_api_key_accepts_the_scope(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    created = await client.post(
        "/api/v1/admin/api-keys",
        headers=_user_headers(admin, org),
        json={"name": "ci", "scopes": [MANAGE]},
    )
    assert created.status_code == 201, created.text
    assert created.json()["scopes"] == [MANAGE]


# ---------------------------------------------------------------------------
# Success path: the bootstrap flow with a service account
# ---------------------------------------------------------------------------


async def test_service_account_runs_bootstrap_flow(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    headers = await _svc_headers(client, admin, org, [MANAGE])

    created = await client.post(
        "/api/v1/evaluation-sets",
        headers=headers,
        json={"name": "CI accuracy (managed)", "description": "Managed by CI."},
    )
    assert created.status_code == 201, created.text
    set_id = created.json()["evaluation_set_id"]
    assert created.json()["owner_id"] is None

    listing = await client.get("/api/v1/evaluation-sets?limit=200", headers=headers)
    assert listing.status_code == 200, listing.text
    assert [item["evaluation_set_id"] for item in listing.json()["items"]] == [set_id]

    patched = await client.patch(
        f"/api/v1/evaluation-sets/{set_id}", headers=headers, json={"description": "New."}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["description"] == "New."

    question = await client.post(
        f"/api/v1/evaluation-sets/{set_id}/questions",
        headers=headers,
        json={
            "question": "How many vacation days?",
            "expected_answer": "25 days",
            "tags": ["ci-managed"],
            "metadata": {"ci_key": "vacation-days"},
        },
    )
    assert question.status_code == 201, question.text
    question_id = question.json()["evaluation_question_id"]
    assert question.json()["owner_id"] is None
    assert question.json()["metadata"] == {"ci_key": "vacation-days"}

    questions = await client.get(
        f"/api/v1/evaluation-sets/{set_id}/questions?limit=200", headers=headers
    )
    assert questions.status_code == 200, questions.text
    assert questions.json()["total"] == 1

    updated = await client.patch(
        f"/api/v1/evaluation-sets/{set_id}/questions/{question_id}",
        headers=headers,
        json={"expected_answer": "26 days"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["expected_answer"] == "26 days"

    published = await client.post(f"/api/v1/evaluation-sets/{set_id}/publish", headers=headers)
    assert published.status_code == 200, published.text
    version = (
        await db_session.execute(
            select(EvaluationDatasetVersion).where(
                EvaluationDatasetVersion.evaluation_set_id == UUID(set_id)
            )
        )
    ).scalar_one()
    assert version.published_by_id is None

    gate = await client.post(
        "/api/v1/quality-gates",
        headers=headers,
        json={"name": "CI accuracy gate (managed)", "thresholds": _THRESHOLDS},
    )
    assert gate.status_code == 201, gate.text
    gate_id = gate.json()["quality_gate_id"]
    assert gate.json()["created_by_id"] is None

    gates = await client.get("/api/v1/quality-gates", headers=headers)
    assert gates.status_code == 200, gates.text
    assert [item["quality_gate_id"] for item in gates.json()["items"]] == [gate_id]
    fetched = await client.get(f"/api/v1/quality-gates/{gate_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text

    deleted = await client.delete(
        f"/api/v1/evaluation-sets/{set_id}/questions/{question_id}", headers=headers
    )
    assert deleted.status_code == 204, deleted.text

    for action in (
        "evaluation.set.created",
        "evaluation.set.updated",
        "evaluation.set.published",
        "evaluation.question.created",
        "evaluation.question.updated",
        "evaluation.question.deleted",
        "quality_gate.created",
    ):
        _assert_service_account_actor(await _audit(db_session, org, action))


async def test_user_linked_api_key_records_its_creator(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    key = await client.post(
        "/api/v1/admin/api-keys",
        headers=_user_headers(admin, org),
        json={"name": "ci", "scopes": [MANAGE]},
    )
    assert key.status_code == 201, key.text
    headers = {"Authorization": f"Bearer {key.json()['raw_key']}"}

    created = await client.post("/api/v1/evaluation-sets", headers=headers, json={"name": "By key"})
    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == str(admin.id)
    gate = await client.post(
        "/api/v1/quality-gates", headers=headers, json={"name": "By key", "thresholds": {}}
    )
    assert gate.status_code == 201, gate.text
    assert gate.json()["created_by_id"] == str(admin.id)

    audit = await _audit(db_session, org, "evaluation.set.created")
    assert audit.user_id == admin.id
    assert audit.metadata_json["actor_type"] == "api_key"
    assert audit.metadata_json["credential_id"] == key.json()["id"]


# ---------------------------------------------------------------------------
# Missing scope
# ---------------------------------------------------------------------------


async def test_ci_scopes_without_manage_are_refused(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    evset, question = await _seed_set_with_question(db_session, org)
    gate = await _seed_gate(db_session, org, admin)
    headers = await _svc_headers(
        client, admin, org, ["evaluations:run", "quality_gates:run", "documents:write"]
    )
    set_path = f"/api/v1/evaluation-sets/{evset.id}"
    question_path = f"{set_path}/questions/{question.id}"
    calls = [
        ("GET", "/api/v1/evaluation-sets", None),
        ("POST", "/api/v1/evaluation-sets", {"name": "x"}),
        ("PATCH", set_path, {"description": "x"}),
        ("POST", f"{set_path}/publish", None),
        ("GET", f"{set_path}/questions", None),
        ("POST", f"{set_path}/questions", {"question": "x?"}),
        ("PATCH", question_path, {"question": "y?"}),
        ("DELETE", question_path, None),
        ("GET", "/api/v1/quality-gates", None),
        ("GET", f"/api/v1/quality-gates/{gate.id}", None),
        ("POST", "/api/v1/quality-gates", {"name": "x", "thresholds": {}}),
    ]
    for method, path, body in calls:
        response = await client.request(method, path, headers=headers, json=body)
        assert response.status_code == 403, (method, path, response.text)
        assert response.json()["detail"] == "Token does not have the required scopes"


# ---------------------------------------------------------------------------
# Cross-organisation isolation
# ---------------------------------------------------------------------------


async def test_other_org_token_cannot_see_or_change_sets_and_gates(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin_a, org_a = await _make_admin(db_session)
    evset, question = await _seed_set_with_question(db_session, org_a)
    gate = await _seed_gate(db_session, org_a, admin_a)

    admin_b, org_b = await _make_admin(db_session)
    headers_b = await _svc_headers(client, admin_b, org_b, [MANAGE])
    # Point the org header at org A: the token's own organisation must still win.
    headers_b["X-Organization-ID"] = str(org_a.id)

    set_path = f"/api/v1/evaluation-sets/{evset.id}"
    question_path = f"{set_path}/questions/{question.id}"
    for method, path, body in (
        ("PATCH", set_path, {"description": "hijacked"}),
        ("POST", f"{set_path}/publish", None),
        ("GET", f"{set_path}/questions", None),
        ("POST", f"{set_path}/questions", {"question": "Injected?"}),
        ("PATCH", question_path, {"question": "Changed?"}),
        ("DELETE", question_path, None),
        ("GET", f"/api/v1/quality-gates/{gate.id}", None),
    ):
        response = await client.request(method, path, headers=headers_b, json=body)
        assert response.status_code == 404, (method, path, response.text)

    sets = await client.get("/api/v1/evaluation-sets?limit=200", headers=headers_b)
    assert sets.status_code == 200
    assert sets.json()["items"] == []
    gates = await client.get("/api/v1/quality-gates", headers=headers_b)
    assert gates.status_code == 200
    assert gates.json()["items"] == []

    # Org A's set and question are unchanged.
    await db_session.refresh(evset)
    await db_session.refresh(question)
    assert evset.description is None
    assert evset.status == "draft"
    assert question.question == "What is the refund window?"


async def test_bad_ids_are_not_found(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    headers = await _svc_headers(client, admin, org, [MANAGE])
    for method, path in (
        ("GET", f"/api/v1/evaluation-sets/{_NOT_A_SET}/questions"),
        ("GET", "/api/v1/quality-gates/not-a-uuid"),
        ("POST", f"/api/v1/evaluation-sets/{_NOT_A_SET}/publish"),
    ):
        response = await client.request(method, path, headers=headers)
        assert response.status_code == 404, (method, path, response.text)


# ---------------------------------------------------------------------------
# Routes that stay human-only
# ---------------------------------------------------------------------------


async def test_manage_scope_does_not_open_other_routes(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    evset, _ = await _seed_set_with_question(db_session, org)
    gate = await _seed_gate(db_session, org, admin)
    headers = await _svc_headers(client, admin, org, [MANAGE])
    set_path = f"/api/v1/evaluation-sets/{evset.id}"
    for method, path, body in (
        ("DELETE", set_path, None),
        ("POST", f"{set_path}/duplicate", None),
        ("POST", f"{set_path}/import", {"format": "json", "data": "[]"}),
        ("GET", f"{set_path}/versions", None),
        ("PATCH", f"/api/v1/quality-gates/{gate.id}", {"name": "renamed"}),
        ("DELETE", f"/api/v1/quality-gates/{gate.id}", None),
        ("POST", "/api/v1/evaluations/run", {"evaluation_set_id": str(evset.id)}),
        ("GET", "/api/v1/evaluations/runs", None),
    ):
        response = await client.request(method, path, headers=headers, json=body)
        assert response.status_code == 403, (method, path, response.text)


# ---------------------------------------------------------------------------
# Role checks for people are unchanged
# ---------------------------------------------------------------------------


async def _add_member(db_session: AsyncSession, org: Organization, role: OrganizationRole) -> User:
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex[:8]}",
        email=f"u-{uuid4().hex[:8]}@test.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db_session.commit()
    return user


async def test_roles_still_decide_for_people(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    admin_headers = _user_headers(admin, org)

    created = await client.post(
        "/api/v1/evaluation-sets", headers=admin_headers, json={"name": "A"}
    )
    assert created.status_code == 201, created.text
    assert created.json()["owner_id"] == str(admin.id)
    gate = await client.post(
        "/api/v1/quality-gates", headers=admin_headers, json={"name": "G", "thresholds": {}}
    )
    assert gate.status_code == 201, gate.text
    assert gate.json()["created_by_id"] == str(admin.id)
    audit = await _audit(db_session, org, "quality_gate.created")
    assert audit.user_id == admin.id
    assert "actor_type" not in audit.metadata_json

    member = await _add_member(db_session, org, OrganizationRole.member)
    member_headers = _user_headers(member, org)
    by_member = await client.post(
        "/api/v1/evaluation-sets", headers=member_headers, json={"name": "M"}
    )
    assert by_member.status_code == 201, by_member.text
    member_gate = await client.post(
        "/api/v1/quality-gates", headers=member_headers, json={"name": "M", "thresholds": {}}
    )
    assert member_gate.status_code == 403
    assert member_gate.json()["detail"] == "Insufficient role for requested operation"
    member_publish = await client.post(
        f"/api/v1/evaluation-sets/{created.json()['evaluation_set_id']}/publish",
        headers=member_headers,
    )
    assert member_publish.status_code == 403

    viewer = await _add_member(db_session, org, OrganizationRole.viewer)
    viewer_headers = _user_headers(viewer, org)
    assert (await client.get("/api/v1/evaluation-sets", headers=viewer_headers)).status_code == 200
    assert (await client.get("/api/v1/quality-gates", headers=viewer_headers)).status_code == 200
    by_viewer = await client.post(
        "/api/v1/evaluation-sets", headers=viewer_headers, json={"name": "V"}
    )
    assert by_viewer.status_code == 403


# ---------------------------------------------------------------------------
# Who may grant the scope
# ---------------------------------------------------------------------------

_CREATE_ROUTES = (
    ("/api/v1/admin/api-keys", {"name": "ci"}),
    ("/api/v1/admin/service-accounts", {"name": "ci", "environment": "ci"}),
)


async def test_developer_cannot_grant_the_manage_scope(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    """A developer may create credentials but not one stronger than themselves."""
    _, org = await _make_admin(db_session)
    developer = await _add_member(db_session, org, OrganizationRole.developer)
    headers = _user_headers(developer, org)
    for path, body in _CREATE_ROUTES:
        refused = await client.post(path, headers=headers, json={**body, "scopes": [MANAGE]})
        assert refused.status_code == 403, (path, refused.text)
        assert refused.json()["detail"] == SCOPE_GRANT_DENIED_DETAIL
        # Existing scopes keep working for the same creator.
        allowed = await client.post(
            path, headers=headers, json={**body, "scopes": ["evaluations:run"]}
        )
        assert allowed.status_code == 201, (path, allowed.text)


async def test_admin_can_grant_the_manage_scope(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    admin, org = await _make_admin(db_session)
    headers = _user_headers(admin, org)
    for path, body in _CREATE_ROUTES:
        created = await client.post(
            path, headers=headers, json={**body, "scopes": [MANAGE, "quality_gates:run"]}
        )
        assert created.status_code == 201, (path, created.text)
        assert MANAGE in created.json()["scopes"]


async def test_publish_of_a_set_removed_meanwhile_is_not_found(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The set is checked first; a set gone before the publish write is still a 404."""
    admin, org = await _make_admin(db_session)
    evset, _ = await _seed_set_with_question(db_session, org)
    headers = await _svc_headers(client, admin, org, [MANAGE])

    async def gone(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(EvaluationRepository, "publish_evaluation_set", gone)
    response = await client.post(f"/api/v1/evaluation-sets/{evset.id}/publish", headers=headers)
    assert response.status_code == 404, response.text


async def test_repository_publish_is_organisation_scoped(db_session: AsyncSession) -> None:
    """The repository itself returns None for another organisation's or an unknown set."""
    _, org_a = await _make_admin(db_session)
    _, org_b = await _make_admin(db_session)
    evset, _ = await _seed_set_with_question(db_session, org_a)
    repo = EvaluationRepository()
    for set_id, org_id in ((evset.id, org_b.id), (uuid4(), org_a.id)):
        published = await repo.publish_evaluation_set(
            db_session, evaluation_set_id=set_id, organization_id=org_id, published_by_id=None
        )
        assert published is None


async def test_other_org_empty_set_publish_is_not_found(
    client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    """An empty set of another organisation answers 404, not the 409 of an empty own set."""
    _, org_a = await _make_admin(db_session)
    empty = await EvaluationRepository().create_evaluation_set(
        db_session, organization_id=org_a.id, name="Empty"
    )
    await db_session.commit()
    admin_b, org_b = await _make_admin(db_session)
    headers_b = await _svc_headers(client, admin_b, org_b, [MANAGE])
    other = await client.post(f"/api/v1/evaluation-sets/{empty.id}/publish", headers=headers_b)
    assert other.status_code == 404, other.text

    own = await EvaluationRepository().create_evaluation_set(
        db_session, organization_id=org_b.id, name="Own empty"
    )
    await db_session.commit()
    mine = await client.post(f"/api/v1/evaluation-sets/{own.id}/publish", headers=headers_b)
    assert mine.status_code == 409, mine.text
