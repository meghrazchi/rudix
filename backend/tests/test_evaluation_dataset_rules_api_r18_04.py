"""Question rule fields on the builder API (R18-04): create, patch, import, export, versions,
validate and tenancy."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations import dataset_io
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from tests import test_evaluation_dataset_builder_f147 as base
from tests.test_evaluation_dataset_rules_r18_04 import _q

dataset_builder_client = base.dataset_builder_client
_repo = EvaluationRepository()
BASE = "/api/v1/evaluation-sets"


# --- HTTP -----------------------------------------------------------------------------------


async def _auth(db_session: AsyncSession, role: Any = base.OrganizationRole.admin) -> Any:
    user, org = await base._seed_org_and_user(db_session, role=role)
    headers = base._headers(token=base._token(user, org), org_id=str(org.id))
    return user, org, headers


@pytest.mark.asyncio
async def test_question_api_round_trips_the_rule_fields(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="API")
    await db_session.commit()
    created = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={
            "question": "How many days?",
            "expected_answer": "Twenty",
            "expected_sources": [
                {"document_id": str(document.id), "page_number": 2},
                {"page_number": 7},
            ],
            "expected_behavior": "answer",
            "required_facts": [" twenty days "],
            "forbidden_content": ["thirty"],
            "weight": 2.5,
            "split": "dev",
            "tags": ["leave"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["expected_behavior"] == "answer" and body["split"] == "dev"
    assert body["required_facts"] == ["twenty days"] and body["weight"] == 2.5
    assert body["expected_document_id"] == str(document.id)  # first source feeds the legacy field
    assert [s["page_number"] for s in body["expected_sources"]] == [2, 7]
    assert body["expected_sources"][0]["document_version_id"] is None  # no version yet
    question_id = body["evaluation_question_id"]

    # A legacy-only client keeps working and gets a one-element list.
    legacy = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "legacy", "expected_document_id": str(document.id)},
    )
    assert legacy.status_code == 201
    assert legacy.json()["expected_sources"][0]["document_id"] == str(document.id)
    assert legacy.json()["expected_behavior"] is None and legacy.json()["split"] is None

    patched = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={
            "split": None,
            "weight": 1.5,
            "expected_behavior": "clarify",
            "required_facts": [" a "],
            "forbidden_content": ["b"],
        },
    )
    assert patched.status_code == 200
    assert patched.json()["split"] is None and patched.json()["weight"] == 1.5
    assert patched.json()["expected_behavior"] == "clarify"
    assert patched.json()["required_facts"] == ["a"]
    assert patched.json()["forbidden_content"] == ["b"]
    cleared = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"required_facts": None},
    )
    assert cleared.json()["required_facts"] == []
    created_null = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "nulls", "required_facts": None, "forbidden_content": None},
    )
    assert created_null.status_code == 201 and created_null.json()["forbidden_content"] == []
    assert len(patched.json()["expected_sources"]) == 2  # untouched by a rules-only patch

    moved = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"expected_document_id": str(document.id)},
    )
    assert moved.status_code == 200
    # Only the first source follows the edit; the other source is kept (R18-04 review).
    sources = moved.json()["expected_sources"]
    assert [s["document_id"] for s in sources] == [str(document.id), None]
    assert [s["page_number"] for s in sources] == [2, 7]

    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "weight": 0},
    )
    assert bad.status_code == 422
    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "required_facts": [" "]},
    )
    assert bad.status_code == 422
    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "forbidden_content": ["y" * 501]},
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_a_source_in_another_organization_is_not_found(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    other_user, other_org, _ = await _auth(db_session)
    foreign = await base._seed_document(db_session, organization=other_org, uploader=other_user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Iso")
    await db_session.commit()
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "expected_sources": [{"document_id": str(foreign.id)}]},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_import_api_checks_documents_of_the_organization_only(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    other_user, other_org, _ = await _auth(db_session)
    mine = await base._seed_document(db_session, organization=org, uploader=user)
    foreign = await base._seed_document(db_session, organization=other_org, uploader=other_user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Imp")
    await db_session.commit()
    data = json.dumps(
        [
            {"question": "mine", "expected_document_id": str(mine.id), "split": "dev"},
            {"question": "theirs", "expected_document_id": str(foreign.id)},
            {"question": "nodoc"},
        ]
    )
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "json", "data": data}
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 2
    assert response.json()["validation_errors"] == ["Row 2: expected document not found"]
    csv_data = "question,split,weight\ncsv question,dev,2\n"
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "csv", "data": csv_data}
    )
    assert response.json()["imported"] == 1


@pytest.mark.asyncio
async def test_export_and_versions_round_trip_through_the_api(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Exp")
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="q1",
        expected_answer="a",
        expected_document_id=document.id,
        expected_page_number=1,
        rules={"split": "dev", "required_facts": ["f"], "weight": 2.0},
    )
    await db_session.commit()
    published = await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    assert published.status_code == 200
    # Edit after publishing: the version keeps what was published.
    question = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=evset.id))[
        0
    ]
    question.split = "test"
    question.required_facts = ["changed"]
    await db_session.commit()

    live = await dataset_builder_client.get(f"{BASE}/{evset.id}/export", headers=headers)
    assert live.status_code == 200
    assert json.loads(live.json()["data"])[0]["required_facts"] == ["changed"]
    version = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export",
        headers=headers,
        params={"version_number": published.json()["version_number"]},
    )
    row = json.loads(version.json()["data"])[0]
    assert row["split"] == "dev" and row["required_facts"] == ["f"] and row["weight"] == 2.0
    assert row["expected_sources"][0]["document_id"] == str(document.id)
    as_csv = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"format": "csv"}
    )
    assert as_csv.json()["format"] == "csv" and as_csv.json()["data"].startswith("question,")
    # Import what was exported into a second dataset.
    copy = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Copy")
    await db_session.commit()
    imported = await dataset_builder_client.post(
        f"{BASE}/{copy.id}/import",
        headers=headers,
        json={"format": "json", "data": version.json()["data"]},
    )
    assert imported.json() == {"imported": 1, "skipped_duplicates": 0, "validation_errors": []}
    stored = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=copy.id))[0]
    assert (stored.split, stored.required_facts, stored.weight) == ("dev", ["f"], 2.0)

    missing = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"version_number": 99}
    )
    assert missing.status_code == 404
    bad_id = await dataset_builder_client.get(f"{BASE}/not-a-uuid/export", headers=headers)
    assert bad_id.status_code == 404


@pytest.mark.asyncio
async def test_export_of_a_version_published_before_snapshots_held_questions_conflicts(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    from sqlalchemy import select

    from app.models.evaluation import EvaluationDatasetVersion

    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Old")
    await _repo.create_evaluation_question(db_session, evaluation_set_id=evset.id, question="q")
    await db_session.commit()
    await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    version.snapshot = {"question_count": 1}
    await db_session.commit()
    response = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"version_number": 1}
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_export_is_scoped_to_the_organization(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, _org, headers = await _auth(db_session)
    _other_user, other_org, _ = await _auth(db_session)
    foreign = await _repo.create_evaluation_set(db_session, organization_id=other_org.id, name="F")
    await db_session.commit()
    response = await dataset_builder_client.get(f"{BASE}/{foreign.id}/export", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_validate_endpoint_reports_the_new_issue_types(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Val")
    await db_session.commit()
    empty = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    assert empty.json()["is_valid"] is False
    assert empty.json()["issues"][0]["issue_type"] == "empty_dataset"
    await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="gone", expected_document_id=document.id
    )
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="conflict",
        expected_answer="x",
        rules={"expected_behavior": "refuse"},
    )
    question = await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="lang"
    )
    question.question_language = "xx"
    document.status = "deleted"
    await db_session.commit()
    response = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    types = {issue["issue_type"] for issue in response.json()["issues"]}
    assert types == {"deleted_source", "behavior_conflict", "invalid_language"}


@pytest.mark.asyncio
async def test_validate_reports_documents_the_member_may_not_view(
    dataset_builder_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.services import dataset_health

    user, org, headers = await _auth(db_session, role=base.OrganizationRole.member)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Acl")
    await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="q", expected_document_id=document.id
    )
    await db_session.commit()

    async def deny(*_a: Any, **_k: Any) -> list[Any]:
        return []

    monkeypatch.setattr(dataset_health, "filter_authorized_documents", deny)
    response = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    assert [i["issue_type"] for i in response.json()["issues"]] == ["inaccessible_document"]


# --- workspace export and import (admin portability) ----------------------------------------


@pytest.mark.asyncio
async def test_workspace_export_and_import_carry_the_rule_fields(
    db_session: AsyncSession,
) -> None:
    from app.domains.admin.schemas.portability import (
        WorkspaceExportRequest,
        WorkspaceImportRequest,
    )
    from app.domains.admin.services.portability_service import WorkspacePortabilityService
    from tests.test_portability_service_cov2 import _org

    service = WorkspacePortabilityService()
    org_id, user_id = await _org(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org_id, name="Archive")
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="q",
        expected_document_id=uuid4(),
        rules={
            "expected_behavior": "clarify",
            "required_facts": ["f"],
            "forbidden_content": ["x"],
            "weight": 2.0,
            "split": "dev",
        },
    )
    await db_session.flush()
    exported = await service.create_export_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceExportRequest(sections=["evaluation_datasets"]),
    )
    item = exported.artifact_json["sections"]["evaluation_datasets"]["items"][0]
    row = item["questions"][0]
    assert (row["expected_behavior"], row["split"], row["weight"]) == ("clarify", "dev", 2.0)
    assert row["required_facts"] == ["f"] and "expected_document_id" not in row
    # A second organization imports it; the document reference does not travel.
    target_org, target_user = await _org(db_session)
    item["name"] = "Archive imported"
    item["questions"].append(
        {"question": "bad", "split": "val", "weight": -1, "expected_behavior": "x"}
    )
    job = await service.create_import_job(
        db_session,
        organization_id=target_org,
        actor_user_id=target_user,
        request=WorkspaceImportRequest(artifact=exported.artifact_json, apply=True),
    )
    assert job.status != "validation_failed", job.validation_errors_json
    sets = await _repo.list_evaluation_sets(db_session, organization_id=target_org)
    imported = next(s for s in sets if s.name == "Archive imported")
    questions = {
        q.question: q
        for q in await _repo.list_all_evaluation_questions(
            db_session, evaluation_set_id=imported.id
        )
    }
    assert (questions["q"].split, questions["q"].weight) == ("dev", 2.0)
    assert (
        questions["q"].expected_behavior == "clarify"
        and questions["q"].expected_document_id is None
    )
    assert (
        questions["bad"].split,
        questions["bad"].weight,
        questions["bad"].expected_behavior,
    ) == (
        None,
        None,
        None,
    )


# --- remaining branches ---------------------------------------------------------------------


def test_odd_cells_and_sources_in_import_rows() -> None:
    doc = uuid4()
    assert dataset_io.parse_rule_fields({"required_facts": 5})[1]  # not a list or text
    assert dataset_io.parse_rule_fields({"expected_sources": "[]"}) == ({}, [])
    assert dataset_io.parse_rule_fields({"forbidden_content": []}) == ({}, [])
    fields, problems = dataset_io.parse_rule_fields(
        {
            "expected_sources": [
                {"document_id": str(doc)},
                {"document_id": str(doc), "page_number": 2},
            ]
        }
    )
    assert problems == [] and dataset_io.referenced_document_ids(fields) == [doc]


def test_snapshot_entries_with_bad_ids_build_nothing() -> None:
    from app.domains.evaluations.dataset_snapshot import question_from_entry

    set_id = uuid4()
    assert question_from_entry({"id": "nope", "question": "q"}, set_id) is None
    assert question_from_entry({"id": str(uuid4()), "question": 5}, set_id) is None
    built = question_from_entry(
        {"id": str(uuid4()), "question": "q", "expected_document_id": "nope", "metadata": 3}, set_id
    )
    assert built is not None and built.expected_document_id is None and built.metadata_json == {}


@pytest.mark.asyncio
async def test_validate_reports_a_stale_reference(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.services import dataset_health

    org, doc, current = uuid4(), uuid4(), uuid4()
    document = SimpleNamespace(
        id=doc, status="indexed", organization_id=org, current_version_id=current
    )

    async def load(_session: Any, _questions: Any) -> dict[Any, Any]:
        return {doc: document}

    monkeypatch.setattr(dataset_health, "load_reference_documents", load)
    stale = _q(expected_sources=[{"document_id": str(doc), "document_version_id": str(uuid4())}])
    issues = await dataset_health.validate_questions(
        db_session, organization_id=org, questions=[stale]
    )
    assert [i["issue_type"] for i in issues] == ["reference_stale"]
    assert dataset_health.failing_code(issues) is None  # reported as reference_missing in a run


@pytest.mark.asyncio
async def test_a_page_only_source_needs_no_document_check(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Pages")
    await db_session.commit()
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "expected_sources": [{"page_number": 3}]},
    )
    assert response.status_code == 201
    assert response.json()["expected_document_id"] is None
    assert response.json()["expected_page_number"] == 3
