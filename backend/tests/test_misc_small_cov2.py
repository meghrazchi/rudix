"""Small remaining branches: OCR detection, upload validation, cleaning, repositories."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.repositories.chunking_profiles import ChunkingProfileRepository
from app.domains.auth.repositories.mfa import OrgLoginPolicyRepository
from app.domains.chat.repositories.chat import ChatRepository
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.schemas.documents import CreateUploadUrlRequest
from app.domains.documents.services import upload_validation
from app.domains.documents.services.ocr_detection import detect_ocr_need
from app.domains.documents.services.ocr_language_config import (
    UnsupportedOcrLanguageError,
    validate_iso_languages,
)
from app.domains.documents.services.ocr_quality_service import OcrQualityService
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_page_text
from app.domains.evaluations.services.eval_index_purge_service import VersionReport
from app.main import _normalize_cors_origin
from app.models import ChatMessage, ChatSession, Organization, OrganizationMember, User
from app.models.enums import ChatRole, OcrQualityStatus, OrganizationRole


def _section(page: int, chars: int) -> ExtractedSection:
    return ExtractedSection(page_number=page, text="x" * chars, char_count=chars)


def test_ocr_detection_modes() -> None:
    empty = detect_ocr_need([])
    assert (empty.requires_ocr, empty.mode, empty.page_count) == (False, "unknown", 0)
    assert empty.reason == "no pages to evaluate"

    scanned = detect_ocr_need([_section(1, 0), _section(2, 5)])
    assert (scanned.requires_ocr, scanned.mode) == (True, "scanned")
    assert scanned.ocr_candidate_pages == [1, 2] and scanned.native_text_pages == 0

    mixed = detect_ocr_need([_section(1, 100), _section(2, 0)])
    assert mixed.mode == "mixed" and mixed.ocr_candidate_pages == [2]
    assert mixed.reason == "1 of 2 pages require OCR"

    text = detect_ocr_need([_section(1, 100)])
    assert (text.requires_ocr, text.mode) == (False, "text")


def test_upload_validation_requires_extension_and_content_type() -> None:
    with pytest.raises(ValueError, match="file extension is required"):
        upload_validation._extract_extension("README")
    with pytest.raises(ValueError, match="unsupported file extension"):
        upload_validation._extract_extension("run.exe")
    with pytest.raises(ValueError, match="content type is required"):
        upload_validation._normalize_content_type("   ")
    with pytest.raises(ValueError, match="content type is required"):
        upload_validation._normalize_content_type(None)
    assert upload_validation._normalize_content_type(" Text/Plain ; charset=utf-8") == "text/plain"

    with pytest.raises(ValueError, match="file extension is required"):
        upload_validation.validate_upload(
            filename="noext", content_type="text/plain", content=b"x", max_size_bytes=10
        )
    with pytest.raises(ValueError, match="content type is required"):
        upload_validation.validate_upload(
            filename="a.txt", content_type=None, content=b"x", max_size_bytes=10
        )


def test_clean_page_text_drops_lone_surrogates_and_control_characters() -> None:
    cleaned, stats = clean_page_text("ok\ud800 text\x00 \x85end\n\tkept")
    assert cleaned == "ok text end\nkept"  # leading tabs are trimmed by normalisation
    assert stats.invalid_characters_removed >= 2
    assert stats.chars_before > stats.chars_after


def test_ocr_quality_classification_edges() -> None:
    service = OcrQualityService()
    assert (
        service.classify(
            avg_confidence=None, ocr_status="completed", ocr_applied=True, file_type="pdf"
        )
        == OcrQualityStatus.not_required
    )
    assert (
        service.classify(avg_confidence=0.2, ocr_status="failed", ocr_applied=True, file_type="pdf")
        == OcrQualityStatus.failed
    )
    assert (
        service.classify(
            avg_confidence=0.99, ocr_status="completed", ocr_applied=False, file_type="pdf"
        )
        == OcrQualityStatus.not_required
    )
    quality_map = service.build_quality_map(
        [
            SimpleNamespace(id=UUID(int=1), ocr_quality_status="low"),
            SimpleNamespace(id=None, ocr_quality_status="high"),
            SimpleNamespace(ocr_quality_status="high"),
            SimpleNamespace(id=UUID(int=2), ocr_quality_status=None),
        ]
    )
    assert quality_map == {str(UUID(int=1)): "low", str(UUID(int=2)): OcrQualityStatus.not_required}


def test_ocr_language_validation_skips_blank_codes() -> None:
    assert validate_iso_languages([" ", "", "EN", "en"]) == ["en"]
    with pytest.raises(UnsupportedOcrLanguageError, match="Unsupported OCR language"):
        validate_iso_languages(["xx"])


def test_version_report_serialises() -> None:
    report = VersionReport(
        organization_id="org", index_version="eval-1", classification="eval", chunk_count=3
    )
    assert report.as_dict() == {
        "organization_id": "org",
        "index_version": "eval-1",
        "classification": "eval",
        "chunk_count": 3,
        "point_count": 0,
        "chunks_deleted": 0,
        "points_deleted": 0,
    }


def test_upload_request_rejects_backslash_and_slash_paths() -> None:
    assert CreateUploadUrlRequest(filename="a.pdf", file_type="pdf", file_size_bytes=1)
    for name in ("dir\\evil.pdf", "dir/evil.pdf"):
        with pytest.raises(ValidationError, match="path separators"):
            CreateUploadUrlRequest(filename=name, file_type="pdf", file_size_bytes=1)


def test_cors_origin_normalisation() -> None:
    assert _normalize_cors_origin("https://app.example.com/path?x=1") == "https://app.example.com"
    assert _normalize_cors_origin("app.example.com/") == "app.example.com"


async def test_login_policies_for_no_organizations_is_empty(db_session: AsyncSession) -> None:
    assert (
        await OrgLoginPolicyRepository().list_for_organizations(db_session, organization_ids=[])
        == []
    )
    organization = Organization(name="mfa-cov", slug="mfa-cov")
    db_session.add(organization)
    await db_session.flush()
    policy = await OrgLoginPolicyRepository().get_or_create(
        db_session, organization_id=organization.id
    )
    listed = await OrgLoginPolicyRepository().list_for_organizations(
        db_session, organization_ids=[organization.id]
    )
    assert [p.id for p in listed] == [policy.id]


@pytest_asyncio.fixture
async def seeded(db_session: AsyncSession) -> tuple[UUID, UUID]:
    organization = Organization(name="misc-cov", slug="misc-cov")
    db_session.add(organization)
    await db_session.flush()
    user = User(organization_id=organization.id, external_auth_id="misc", email="m@example.com")
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=organization.id, user_id=user.id, role=OrganizationRole.owner.value
        )
    )
    await db_session.flush()
    return organization.id, user.id


async def test_org_default_chunking_profile_lookup(
    db_session: AsyncSession, seeded: tuple[UUID, UUID]
) -> None:
    org_id, user_id = seeded
    repo = ChunkingProfileRepository()
    assert await repo.get_org_default(db_session, organization_id=org_id) is None

    await repo.create(
        db_session,
        organization_id=org_id,
        created_by_user_id=user_id,
        name="Plain",
        slug="plain",
        config_json={},
    )
    default = await repo.create(
        db_session,
        organization_id=org_id,
        created_by_user_id=user_id,
        name="Default",
        slug="default",
        config_json={},
        is_default=True,
    )
    found = await repo.get_org_default(db_session, organization_id=org_id)
    assert found is not None and found.id == default.id
    assert await repo.get_org_default(db_session, organization_id=uuid4()) is None


async def test_citations_with_filename_join_the_document(
    db_session: AsyncSession, seeded: tuple[UUID, UUID]
) -> None:
    org_id, user_id = seeded
    document = await DocumentRepository().create_document(
        db_session,
        organization_id=org_id,
        uploaded_by_user_id=user_id,
        filename="policy.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key="misc/policy.pdf",
    )
    chat = ChatSession(organization_id=org_id, user_id=user_id, title="t")
    db_session.add(chat)
    await db_session.flush()
    message = ChatMessage(chat_session_id=chat.id, role=ChatRole.assistant.value, content="a")
    db_session.add(message)
    await db_session.flush()

    repo = ChatRepository()
    await repo.create_citation(
        db_session,
        chat_message_id=message.id,
        document_id=document.id,
        chunk_id=uuid4(),
        text_snippet="snippet",
        page_number=2,
    )
    rows = await repo.list_citations_for_message_with_filename(
        db_session, chat_message_id=message.id
    )
    assert [(c.text_snippet, name) for c, name in rows] == [("snippet", "policy.pdf")]
    assert (
        await repo.list_citations_for_message_with_filename(db_session, chat_message_id=uuid4())
        == []
    )
