"""Branch coverage for ``EvaluationRepository`` (updates, imports, validation, filters)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models import Organization, OrganizationMember, User
from app.models.enums import DocumentStatus, OrganizationRole

repo = EvaluationRepository()


async def _org(db: AsyncSession, slug: str) -> tuple[UUID, UUID]:
    organization = Organization(name=slug, slug=slug)
    db.add(organization)
    await db.flush()
    user = User(
        organization_id=organization.id,
        external_auth_id=f"ext-{slug}",
        email=f"{slug}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.owner.value,
        )
    )
    await db.flush()
    return organization.id, user.id


@pytest_asyncio.fixture
async def org(db_session: AsyncSession) -> tuple[UUID, UUID]:
    return await _org(db_session, "eval-cov-a")


async def _document(
    db: AsyncSession, org_id: UUID, user_id: UUID, name: str, status: str | None = None
) -> UUID:
    document = await DocumentRepository().create_document(
        db,
        organization_id=org_id,
        uploaded_by_user_id=user_id,
        filename=name,
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"cov/{name}",
    )
    if status is not None:
        document.status = status
        await db.flush()
    return document.id


async def test_update_set_and_duplicate_cover_scope_and_missing(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    eval_set = await repo.create_evaluation_set(
        db_session, organization_id=org_id, name="Base", description="d", scope={"a": 1}
    )
    updated = await repo.update_evaluation_set(
        db_session,
        evaluation_set_id=eval_set.id,
        organization_id=org_id,
        name="Renamed",
        description="new",
        scope={"collection": "c1"},
    )
    assert updated is not None
    assert (updated.name, updated.description, updated.scope_json) == (
        "Renamed",
        "new",
        {"collection": "c1"},
    )
    assert (
        await repo.update_evaluation_set(
            db_session, evaluation_set_id=eval_set.id, organization_id=uuid4(), name="x"
        )
        is None
    )

    await repo.create_evaluation_question(
        db_session,
        evaluation_set_id=eval_set.id,
        question="Q?",
        expected_answer="A",
        metadata={"tags": ["t"]},
    )
    copy = await repo.duplicate_evaluation_set(
        db_session,
        evaluation_set_id=eval_set.id,
        organization_id=org_id,
        new_name="Copy",
        owner_id=user_id,
    )
    assert copy is not None and copy.id != eval_set.id
    assert copy.scope_json == {"collection": "c1"}
    copied = await repo.list_all_evaluation_questions(db_session, evaluation_set_id=copy.id)
    assert [(q.question, q.expected_answer, q.metadata_json) for q in copied] == [
        ("Q?", "A", {"tags": ["t"]})
    ]
    assert (
        await repo.duplicate_evaluation_set(
            db_session,
            evaluation_set_id=eval_set.id,
            organization_id=uuid4(),
            new_name="Nope",
        )
        is None
    )


async def test_update_question_sets_and_clears_every_field(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    doc_id = await _document(db_session, org_id, user_id, "d.pdf")
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org_id, name="S")
    created = await repo.create_evaluation_question(
        db_session,
        evaluation_set_id=eval_set.id,
        question="Original",
        expected_answer="old",
        expected_document_id=doc_id,
        expected_page_number=2,
        difficulty="easy",
    )

    set_all = await repo.update_evaluation_question(
        db_session,
        evaluation_question_id=created.id,
        evaluation_set_id=eval_set.id,
        question="Changed",
        expected_answer="new",
        expected_document_id=doc_id,
        expected_page_number=5,
        difficulty="hard",
        metadata={"k": "v"},
        question_language="de",
        expected_answer_language="en",
        source_language="fr",
        translation_notes="note",
    )
    assert set_all is not None
    assert (set_all.question, set_all.expected_answer, set_all.expected_page_number) == (
        "Changed",
        "new",
        5,
    )
    assert (set_all.difficulty, set_all.metadata_json) == ("hard", {"k": "v"})
    assert (
        set_all.question_language,
        set_all.expected_answer_language,
        set_all.source_language,
        set_all.translation_notes,
    ) == ("de", "en", "fr", "note")

    cleared = await repo.update_evaluation_question(
        db_session,
        evaluation_question_id=created.id,
        evaluation_set_id=eval_set.id,
        expected_answer="ignored",
        clear_expected_answer=True,
        clear_expected_document=True,
        clear_expected_page=True,
        clear_difficulty=True,
    )
    assert cleared is not None
    assert cleared.expected_answer is None
    assert cleared.expected_document_id is None
    assert cleared.expected_page_number is None
    assert cleared.difficulty is None
    assert cleared.question == "Changed"

    assert (
        await repo.update_evaluation_question(
            db_session,
            evaluation_question_id=uuid4(),
            evaluation_set_id=eval_set.id,
            question="x",
        )
        is None
    )


async def test_count_questions_by_set_scopes_to_organization(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, _ = org
    other_org, _ = await _org(db_session, "eval-cov-b")
    mine = await repo.create_evaluation_set(db_session, organization_id=org_id, name="Mine")
    theirs = await repo.create_evaluation_set(db_session, organization_id=other_org, name="Theirs")
    await repo.create_evaluation_question(db_session, evaluation_set_id=mine.id, question="1")
    await repo.create_evaluation_question(db_session, evaluation_set_id=mine.id, question="2")
    await repo.create_evaluation_question(db_session, evaluation_set_id=theirs.id, question="3")

    assert (
        await repo.count_evaluation_questions_by_set(
            db_session, organization_id=org_id, evaluation_set_ids=[]
        )
        == {}
    )
    counts = await repo.count_evaluation_questions_by_set(
        db_session, organization_id=org_id, evaluation_set_ids=[mine.id, theirs.id]
    )
    assert counts == {mine.id: 2}


async def test_bulk_import_json_errors_and_row_parsing(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, _ = org
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org_id, name="Imp")

    bad = await repo.bulk_import_questions(
        db_session,
        evaluation_set_id=eval_set.id,
        raw_data="{not json",
        fmt="json",
        skip_duplicates=False,
    )
    assert bad[:2] == (0, 0)
    assert len(bad[2]) == 1 and bad[2][0].startswith("JSON parse error: ")

    imported, skipped, errors = await repo.bulk_import_questions(
        db_session,
        evaluation_set_id=eval_set.id,
        raw_data='{"question": "not a list"}',
        fmt="json",
        skip_duplicates=False,
    )
    assert (imported, skipped, errors) == (0, 0, [])

    payload = (
        '[{"question": "Q one", "answer": "A1", "page": "3", "difficulty": " HARD ",'
        ' "tags": "x, y,"},'
        ' {"question": "Q two", "expected_page_number": "abc", "difficulty": "weird"},'
        ' {"question": "Q three", "expected_page_number": "0"},'
        ' {"question": "  "},'
        ' {"question": "q one"}]'
    )
    imported, skipped, errors = await repo.bulk_import_questions(
        db_session,
        evaluation_set_id=eval_set.id,
        raw_data=payload,
        fmt="json",
        skip_duplicates=True,
    )
    assert (imported, skipped) == (3, 1)
    assert errors == ["Row 4: question is required"]
    stored = {
        q.question: q
        for q in await repo.list_all_evaluation_questions(db_session, evaluation_set_id=eval_set.id)
    }
    assert stored["Q one"].expected_answer == "A1"
    assert stored["Q one"].expected_page_number == 3
    assert stored["Q one"].difficulty == "hard"
    assert stored["Q one"].metadata_json == {"tags": ["x", "y"]}
    assert stored["Q two"].expected_page_number is None and stored["Q two"].difficulty is None
    assert stored["Q three"].expected_page_number is None


async def test_bulk_import_csv_limits_rows(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, _ = org
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org_id, name="Csv")
    lines = ["question,expected_answer"] + [f"Question {i},Answer {i}" for i in range(1005)]
    imported, skipped, errors = await repo.bulk_import_questions(
        db_session,
        evaluation_set_id=eval_set.id,
        raw_data="\n".join(lines),
        fmt="csv",
        skip_duplicates=False,
    )
    assert errors == ["Import limited to 1000 rows per request"]
    assert skipped == 0
    assert imported == 1000 + 1  # the row that trips the cap is still appended first


async def test_validate_dataset_flags_duplicates_and_bad_sources(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, user_id = org
    other_org, other_user = await _org(db_session, "eval-cov-c")
    good = await _document(db_session, org_id, user_id, "good.pdf")
    deleted = await _document(db_session, org_id, user_id, "gone.pdf", DocumentStatus.deleted.value)
    foreign = await _document(db_session, other_org, other_user, "foreign.pdf")
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org_id, name="V")

    async def add(question: str, doc: UUID | None) -> UUID:
        created = await repo.create_evaluation_question(
            db_session, evaluation_set_id=eval_set.id, question=question, expected_document_id=doc
        )
        return created.id

    dup_a = await add("Same question", good)
    dup_b = await add("same question ", None)
    gone = await add("Deleted source", deleted)
    cross = await add("Foreign source", foreign)

    issues = await repo.validate_dataset(
        db_session, evaluation_set_id=eval_set.id, organization_id=org_id
    )
    by_type = {(i["issue_type"], i["evaluation_question_id"]) for i in issues}
    duplicates = {qid for kind, qid in by_type if kind == "duplicate"}
    assert len(duplicates) == 1 and duplicates <= {str(dup_a), str(dup_b)}
    assert ("deleted_source", str(gone)) in by_type
    assert ("inaccessible_document", str(cross)) in by_type
    assert len(issues) == 3


async def test_run_updates_and_language_filter(
    db_session: AsyncSession, org: tuple[UUID, UUID]
) -> None:
    org_id, _ = org
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org_id, name="R")
    de = await repo.create_evaluation_question(
        db_session, evaluation_set_id=eval_set.id, question="Frage", question_language="de"
    )
    en = await repo.create_evaluation_question(
        db_session, evaluation_set_id=eval_set.id, question="Question", question_language="en"
    )
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=eval_set.id)
    for question in (de, en):
        await repo.create_evaluation_result(
            db_session, evaluation_run_id=run.id, evaluation_question_id=question.id
        )

    assert (
        await repo.update_evaluation_run_status(
            db_session, evaluation_run_id=uuid4(), status="running"
        )
        is None
    )
    assert (
        await repo.update_evaluation_run_config(
            db_session, evaluation_run_id=uuid4(), config_patch={"a": 1}
        )
        is None
    )
    patched = await repo.update_evaluation_run_config(
        db_session, evaluation_run_id=run.id, config_patch={"a": 1}
    )
    assert patched is not None and patched.config == {"a": 1}

    everything = await repo.get_results_with_questions_for_run(db_session, evaluation_run_id=run.id)
    assert {q.question for _, q in everything} == {"Frage", "Question"}
    german = await repo.get_results_with_questions_for_run(
        db_session, evaluation_run_id=run.id, question_language="de"
    )
    assert [q.question for _, q in german] == ["Frage"]
