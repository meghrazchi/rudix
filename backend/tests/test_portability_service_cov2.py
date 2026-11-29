"""Coverage round 2: workspace portability helpers, export sections and import apply paths."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.schemas.portability import (
    WorkspaceExportRequest,
    WorkspaceImportRequest,
)
from app.domains.admin.services import portability_service as mod
from app.domains.admin.services.portability_service import WorkspacePortabilityService
from app.models.collection import Collection, CollectionAccessGrant
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationSet,
)
from app.models.governance import OrganizationGovernancePolicy
from app.models.metadata import MetadataField
from app.models.organization import Organization
from app.models.user import User

svc = WorkspacePortabilityService()


def test_pure_helpers() -> None:
    uid = uuid4()
    assert mod._jsonable(date(2026, 1, 2)) == "2026-01-02"
    assert mod._jsonable(datetime(2026, 1, 2, tzinfo=UTC)).startswith("2026-01-02T")
    assert mod._jsonable(uid) == str(uid)
    assert mod._jsonable(Decimal("1.5")) == 1.5
    assert mod._jsonable({"a": [uid, {"b": Decimal("2")}]}) == {"a": [str(uid), {"b": 2.0}]}
    assert mod._jsonable("x") == "x"
    assert mod._redact_inline_secrets("api_key=abc Bearer tok.en") == "api_key=*** Bearer ***"
    assert mod._clean_string("   ", 5) is None
    assert mod._clean_string(" abcdef ", 3) == "abc"
    assert mod._clean_string(5, 3) is None
    assert mod._parse_int("7") == 7
    assert mod._parse_int(True) is None and mod._parse_int(None) is None
    assert mod._parse_int("x") is None
    assert mod._utc_datetime(datetime(2026, 1, 1)).tzinfo is UTC
    assert mod._utc_datetime(datetime(2026, 1, 1, tzinfo=UTC)).tzinfo is UTC
    assert mod._safe_list("no") == [] and mod._safe_list([1]) == [1]
    assert mod._section_payload({"sections": "no"}, "x") == {}
    assert mod._section_payload({"sections": {"x": 1}}, "x") == {}
    assert mod._section_payload({"sections": {"x": {"a": 1}}}, "x") == {"a": 1}


def test_bounds_and_import_sections() -> None:
    start, end = svc._datetime_bounds(date(2026, 1, 1), date(2026, 1, 2))
    assert start == datetime(2026, 1, 1, tzinfo=UTC) and end is not None and end.day == 2
    assert svc._datetime_bounds(None, None) == (None, None)
    stmt = select(EvaluationRun)
    bounded = svc._apply_bounds(stmt, EvaluationRun.created_at, (start, end))
    assert str(bounded).count("created_at") >= 3
    assert svc._apply_bounds(stmt, EvaluationRun.created_at, (None, None)) is stmt
    assert svc._import_sections({"sections": "bad"}) == []
    assert svc._import_sections({"sections": {"collections": {}, "audit_logs": {}}}) == [
        "collections"
    ]


async def _org(db: AsyncSession) -> tuple[UUID, UUID]:
    org = Organization(name="Port", slug=f"port-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"p-{uuid4()}", email=f"{uuid4().hex[:6]}@p.test"
    )
    db.add(user)
    await db.flush()
    return org.id, user.id


@pytest.mark.asyncio
async def test_export_evaluation_and_settings_sections(db_session: AsyncSession) -> None:
    org_id, user_id = await _org(db_session)
    dataset = EvaluationSet(organization_id=org_id, name="DS", owner_id=user_id, description="d")
    db_session.add(dataset)
    await db_session.flush()
    question = EvaluationQuestion(
        evaluation_set_id=dataset.id,
        question="What?",
        expected_answer="That",
        expected_page_number=2,
        owner_id=user_id,
        metadata_json={"token": "secret-value", "note": "n"},
    )
    db_session.add(question)
    await db_session.flush()
    run = EvaluationRun(
        evaluation_set_id=dataset.id,
        status="completed",
        config={"k": 1},
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
        model_profile_key="m",
        provider_type="openai",
        provider_profile="cloud",
    )
    db_session.add(run)
    await db_session.flush()
    db_session.add(
        EvaluationResult(
            evaluation_run_id=run.id,
            evaluation_question_id=question.id,
            generated_answer="password=hunter2 answer",
            retrieval_score=0.5,
            latency_ms=12,
            details={"api_key": "zzz"},
        )
    )
    db_session.add(
        OrganizationGovernancePolicy(
            organization_id=org_id,
            max_total_cost_usd=Decimal("2.50"),
            allowed_tool_names_json=["a"],
        )
    )
    await db_session.flush()

    request = WorkspaceExportRequest(
        sections=["evaluation_datasets", "evaluation_results", "settings"],
        **{"from": date(2000, 1, 1), "to": date(2999, 1, 1)},
    )
    job = await svc.create_export_job(
        db_session, organization_id=org_id, actor_user_id=user_id, request=request
    )
    assert job.status == "completed"
    sections = job.artifact_json["sections"]

    ds = sections["evaluation_datasets"]["items"][0]
    assert ds["name"] == "DS" and ds["questions"][0]["question"] == "What?"
    assert "secret-value" not in str(ds)

    result = sections["evaluation_results"]["items"][0]["results"][0]
    assert result["generated_answer"] == "password=*** answer"
    assert "zzz" not in str(sections["evaluation_results"])
    assert sections["evaluation_results"]["items"][0]["provider_type"] == "openai"

    settings_section = sections["settings"]
    assert settings_section["organization"]["slug"].startswith("port-")
    assert settings_section["governance"]["max_total_cost_usd"] == 2.5
    assert settings_section["governance"]["allowed_tool_names"] == ["a"]
    assert job.records_processed == 2 + 2 + 1  # dataset + question, run + result, settings

    # An organization with neither dataset nor policy exports empty results and no governance.
    other_org, other_user = await _org(db_session)
    empty = await svc.create_export_job(
        db_session,
        organization_id=other_org,
        actor_user_id=other_user,
        request=WorkspaceExportRequest(
            sections=["evaluation_datasets", "evaluation_results", "settings"]
        ),
    )
    assert empty.artifact_json["sections"]["evaluation_datasets"]["items"] == []
    assert empty.artifact_json["sections"]["settings"]["governance"] is None
    unknown = await svc._export_section(
        db_session, section="nope", organization_id=org_id, max_rows=1, bounds=(None, None)
    )
    assert unknown == ({"items": []}, 0)


@pytest.mark.asyncio
async def test_import_validate_only_and_failure_reports(db_session: AsyncSession) -> None:
    org_id, user_id = await _org(db_session)
    ok = {
        "sections": {
            "collections": {"items": [{"name": "C"}]},
            "audit_logs": {"items": []},
            "mystery": {},
            "document_metadata": {
                "documents": [
                    {"filename": "a.pdf", "file_type": "pdf", "retention_class": "archive"}
                ]
            },
        }
    }
    validated = await svc.create_import_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceImportRequest(artifact=ok, apply=False),
    )
    assert validated.status == "validated" and validated.records_processed == 2
    codes = {w["code"] for w in validated.warnings_json}
    assert codes == {"not_imported", "unknown_section", "manifest_only"}
    assert validated.artifact_json["applied"] is False
    assert validated.expires_at is not None
    response = svc.to_response(validated)
    assert response.download_available is True

    no_sections = await svc.create_import_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceImportRequest(artifact={"sections": "nope"}, apply=True),
    )
    assert no_sections.status == "validation_failed"
    assert no_sections.validation_errors_json[0]["code"] == "missing_sections"

    bad = {
        "sections": {
            "collections": {"items": [{"name": " "}, "x", {"name": "ok", "access_policy": "z"}]},
            "document_metadata": {
                "fields": [
                    {"name": "", "field_type": "nope", "sort_order": -1, "allowed_values": "x"},
                    {"name": "n", "field_type": "text", "sort_order": "abc"},
                ],
                "documents": [{"filename": "", "file_type": "exe", "retention_class": "bad"}],
            },
            "evaluation_datasets": {
                "items": [
                    {"name": "", "questions": [{"question": ""}, "str"]},
                    {
                        "name": "ds",
                        "questions": [
                            {"question": "q", "expected_page_number": 0},
                            {"question": "q2", "expected_page_number": "x"},
                        ],
                    },
                ]
            },
        }
    }
    failed = await svc.create_import_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceImportRequest(artifact=bad, apply=True),
    )
    assert failed.status == "validation_failed"
    paths = {e["path"] for e in failed.validation_errors_json}
    assert {
        "items[0].name",
        "items[2].access_policy",
        "fields[0].name",
        "fields[0].field_type",
        "fields[0].sort_order",
        "fields[0].allowed_values",
        "fields[1].sort_order",
        "documents[0].filename",
        "documents[0].file_type",
        "documents[0].retention_class",
        "items[0].questions[0].question",
        "items[0].questions[1].question",
        "items[1].questions[0].expected_page_number",
        "items[1].questions[1].expected_page_number",
    } <= paths
    assert failed.records_failed == len(failed.validation_errors_json)
    assert failed.error_message == "Import artifact failed validation"
    assert svc.to_response(failed).download_available is False


@pytest.mark.asyncio
async def test_import_apply_creates_skips_and_ignores_malformed_items(
    db_session: AsyncSession,
) -> None:
    org_id, user_id = await _org(db_session)
    db_session.add(Collection(organization_id=org_id, name="Existing"))
    db_session.add(
        MetadataField(
            organization_id=org_id,
            name="dup",
            display_name="Dup",
            field_type="text",
            is_required=False,
            is_filterable=True,
            sort_order=0,
            is_active=True,
        )
    )
    db_session.add(EvaluationSet(organization_id=org_id, name="Existing set", owner_id=user_id))
    await db_session.flush()

    artifact: dict[str, Any] = {
        "sections": {
            "collections": {
                "items": [
                    {"name": "Existing"},
                    {"name": "New", "description": " d ", "is_dynamic": True, "rule_schema": {}},
                    {
                        "name": "Granted",
                        "access_policy": "selected_roles",
                        "access_grants": [
                            {"grantee_type": "role", "grantee_value": "admin"},
                            {"grantee_type": "user", "grantee_value": "x"},
                            {"grantee_type": "member", "grantee_value": 5},
                            "junk",
                        ],
                    },
                ]
            },
            "document_metadata": {
                "fields": [
                    {"name": "dup", "field_type": "text"},
                    {
                        "name": "fresh",
                        "field_type": "select",
                        "allowed_values": ["a", "b"],
                        "sort_order": "3",
                        "is_required": True,
                        "description": "desc",
                    },
                    {"name": "neg", "field_type": "number"},
                ]
            },
            "evaluation_datasets": {
                "items": [
                    {"name": "Existing set"},
                    {
                        "name": "Fresh set",
                        "scope": {"k": 1},
                        "questions": [
                            {
                                "question": "Q1",
                                "expected_page_number": "4",
                                "metadata": {"password": "pw", "ok": 1},
                                "difficulty": "easy",
                            },
                            {"question": "Q2", "metadata": "bad"},
                        ],
                    },
                ]
            },
        }
    }
    job = await svc.create_import_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceImportRequest(artifact=artifact, apply=True),
    )
    if job.status == "validation_failed":
        pytest.fail(f"unexpected validation errors: {job.validation_errors_json}")
    assert job.status == "completed" and job.artifact_json["applied"] is True
    summary = job.artifact_json["summary"]
    assert summary["created_records"] == 2 + 2 + 1 and summary["skipped_records"] == 2

    names = set(
        (
            await db_session.execute(
                select(Collection.name).where(Collection.organization_id == org_id)
            )
        )
        .scalars()
        .all()
    )
    assert names == {"Existing", "New", "Granted"}
    grants = (
        await db_session.execute(select(func.count()).select_from(CollectionAccessGrant))
    ).scalar_one()
    assert grants == 1
    orders = {
        f.name: f.sort_order
        for f in (
            await db_session.execute(
                select(MetadataField).where(MetadataField.organization_id == org_id)
            )
        )
        .scalars()
        .all()
    }
    assert orders == {"dup": 0, "fresh": 3, "neg": 0}
    questions = (
        (await db_session.execute(select(EvaluationQuestion).order_by(EvaluationQuestion.question)))
        .scalars()
        .all()
    )
    q1, q2 = questions
    assert q1.expected_page_number == 4 and q2.expected_page_number is None
    assert q1.metadata_json.get("password") != "pw" and q2.metadata_json == {}


@pytest.mark.asyncio
async def test_apply_import_skips_nameless_items_directly(db_session: AsyncSession) -> None:
    org_id, user_id = await _org(db_session)
    created, skipped = await svc._apply_import(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        artifact={
            "sections": {
                "collections": {"items": [{"name": " "}, "x"]},
                "document_metadata": {
                    "fields": [{"name": "", "field_type": "text"}, {"name": "q", "field_type": "?"}]
                },
                "evaluation_datasets": {"items": [{"name": ""}, "junk"]},
            }
        },
    )
    assert (created, skipped) == (0, 0)


@pytest.mark.asyncio
async def test_apply_import_normalises_malformed_values_directly(
    db_session: AsyncSession,
) -> None:
    org_id, user_id = await _org(db_session)
    created, skipped = await svc._apply_import(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        artifact={
            "sections": {
                "collections": {
                    "items": [
                        {
                            "name": "G",
                            "access_grants": [
                                {"grantee_type": "role", "grantee_value": "admin"},
                                {"grantee_type": "user", "grantee_value": "x"},
                                {"grantee_type": "member", "grantee_value": 5},
                                "junk",
                            ],
                        }
                    ]
                },
                "document_metadata": {
                    "fields": [{"name": "neg", "field_type": "number", "sort_order": -2}]
                },
                "evaluation_datasets": {
                    "items": [
                        {
                            "name": "E",
                            "questions": [
                                {"question": "Q", "expected_page_number": 0},
                                {"question": "  "},
                                "junk",
                            ],
                        }
                    ]
                },
            }
        },
    )
    assert (created, skipped) == (3, 0)
    grants = (await db_session.execute(select(CollectionAccessGrant))).scalars().all()
    assert [(g.grantee_type, g.grantee_value) for g in grants] == [("role", "admin")]
    field = (
        await db_session.execute(select(MetadataField).where(MetadataField.name == "neg"))
    ).scalar_one()
    assert field.sort_order == 0
    question = (await db_session.execute(select(EvaluationQuestion))).scalar_one()
    assert question.question == "Q" and question.expected_page_number is None
