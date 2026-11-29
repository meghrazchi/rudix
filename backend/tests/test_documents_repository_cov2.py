"""DocumentRepository: filters, keyset guard, update helpers and their not-found branches."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories import documents as documents_module
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.document import Document, DocumentPage

repo = DocumentRepository()


async def _doc(session: AsyncSession, org: object, name: str, **kw: object) -> Document:
    kwargs: dict[str, object] = {
        "organization_id": org,
        "uploaded_by_user_id": uuid4(),
        "filename": name,
        "file_type": "pdf",
        "storage_bucket": "b",
        "storage_object_key": f"k/{uuid4()}",
    }
    kwargs.update(kw)
    return await repo.create_document(session, **kwargs)  # type: ignore[arg-type]


async def test_list_and_count_apply_quality_type_and_blank_filename_filters(
    db_session: AsyncSession,
) -> None:
    org, other = uuid4(), uuid4()
    good = await _doc(db_session, org, "good.pdf", quality_state="verified")
    await _doc(db_session, org, "notes.txt", file_type="txt")
    await _doc(db_session, other, "foreign.pdf", quality_state="verified")
    await db_session.commit()

    listed = await repo.list_documents(
        db_session, organization_id=org, quality_state="verified", file_type="pdf"
    )
    assert [d.id for d in listed] == [good.id]
    count = await repo.count_documents(
        db_session, organization_id=org, quality_state="verified", file_type="pdf"
    )
    assert count == 1
    # A blank filename query is ignored rather than matching everything-or-nothing.
    assert await repo.count_documents(db_session, organization_id=org, filename_query="  ") == 2
    only_notes = await repo.list_documents(db_session, organization_id=org, file_type="txt")
    assert [d.filename for d in only_notes] == ["notes.txt"]
    assert await repo.count_documents(db_session, organization_id=org, file_type="txt") == 1


async def test_keyset_requires_created_at_sort(db_session: AsyncSession) -> None:
    with pytest.raises(ValueError, match="sort_by='created_at'"):
        await repo.list_documents(
            db_session,
            organization_id=uuid4(),
            sort_by="filename",
            keyset=(None, uuid4()),  # type: ignore[arg-type]
        )


async def test_dlp_ocr_config_and_snapshot_updates_and_missing_document(
    db_session: AsyncSession,
) -> None:
    doc = await _doc(db_session, uuid4(), "a.pdf")
    missing = uuid4()

    updated = await repo.update_document_dlp_result(
        db_session, document_id=doc.id, status="blocked", dlp_scan_result={"hits": 1}
    )
    assert updated is not None and updated.status == "blocked"
    assert updated.dlp_scan_result == {"hits": 1} and updated.error_message is None
    again = await repo.update_document_dlp_result(
        db_session,
        document_id=doc.id,
        status="blocked",
        dlp_scan_result={"hits": 2},
        error_message="pii",
    )
    assert again is not None and again.error_message == "pii"
    assert (
        await repo.update_document_dlp_result(
            db_session, document_id=missing, status="x", dlp_scan_result={}
        )
        is None
    )

    cfg = await repo.update_document_ocr_config(
        db_session, document_id=doc.id, ocr_languages_override="deu+eng"
    )
    assert cfg is not None and cfg.ocr_languages_override == "deu+eng"
    assert (
        await repo.update_document_ocr_config(
            db_session, document_id=missing, ocr_languages_override=None
        )
        is None
    )

    snap = await repo.update_document_extraction_snapshot(
        db_session, document_id=doc.id, extraction_snapshot={"blocks": 3}
    )
    assert snap is not None and snap.extraction_snapshot == {"blocks": 3}
    assert (
        await repo.update_document_extraction_snapshot(
            db_session, document_id=missing, extraction_snapshot={}
        )
        is None
    )


async def test_ocr_quality_embedding_graph_and_language_updates(db_session: AsyncSession) -> None:
    doc = await _doc(db_session, uuid4(), "a.pdf")
    missing = uuid4()

    q = await repo.update_document_ocr_quality(
        db_session,
        document_id=doc.id,
        ocr_quality_snapshot={"pages": 2},
        ocr_quality_status="high",
        ocr_avg_confidence=0.91,
    )
    assert q is not None and q.ocr_quality_status == "high" and q.ocr_avg_confidence == 0.91
    only_snapshot = await repo.update_document_ocr_quality(
        db_session, document_id=doc.id, ocr_quality_snapshot={"pages": 3}
    )
    assert only_snapshot is not None and only_snapshot.ocr_quality_status == "high"
    assert only_snapshot.ocr_quality_snapshot == {"pages": 3}
    assert (
        await repo.update_document_ocr_quality(
            db_session, document_id=missing, ocr_quality_snapshot={}
        )
        is None
    )

    emb = await repo.update_document_embedding_metadata(
        db_session,
        document_id=doc.id,
        embedding_provider_type="openai",
        embedding_vector_dimension=1536,
    )
    assert emb is not None and emb.embedding_vector_dimension == 1536
    assert (
        await repo.update_document_embedding_metadata(
            db_session,
            document_id=missing,
            embedding_provider_type="x",
            embedding_vector_dimension=1,
        )
        is None
    )

    run_id = uuid4()
    graph = await repo.update_document_graph_status(
        db_session,
        document_id=doc.id,
        graph_extraction_status="completed",
        graph_extraction_run_id=run_id,
    )
    assert graph is not None and graph.graph_extraction_run_id == run_id
    assert (
        await repo.update_document_graph_status(
            db_session, document_id=missing, graph_extraction_status="x"
        )
        is None
    )

    lang = await repo.update_document_language(
        db_session,
        document_id=doc.id,
        language="de",
        language_confidence=0.8,
        language_source="auto_detected",
    )
    assert lang is not None and (lang.language, lang.language_source) == ("de", "auto_detected")
    assert (
        await repo.update_document_language(
            db_session,
            document_id=missing,
            language=None,
            language_confidence=None,
            language_source="x",
        )
        is None
    )

    assert (
        await repo.update_document_status(db_session, document_id=missing, status="failed") is None
    )


async def test_page_ocr_confidence_helpers(db_session: AsyncSession) -> None:
    doc = await _doc(db_session, uuid4(), "a.pdf")
    db_session.add_all(
        [
            DocumentPage(document_id=doc.id, page_number=n, text=f"p{n}", char_count=2)
            for n in (1, 2, 3)
        ]
    )
    await db_session.flush()

    single = await repo.update_document_page_ocr_confidence(
        db_session, document_id=doc.id, page_number=2, ocr_confidence=0.7
    )
    assert single is not None and single.ocr_confidence == 0.7
    assert (
        await repo.update_document_page_ocr_confidence(
            db_session, document_id=doc.id, page_number=9, ocr_confidence=0.7
        )
        is None
    )

    assert (
        await repo.update_document_pages_ocr_confidence_bulk(
            db_session, document_id=doc.id, page_confidences={}
        )
        == 0
    )
    updated = await repo.update_document_pages_ocr_confidence_bulk(
        db_session, document_id=doc.id, page_confidences={1: 0.5, 3: 0.9, 99: 0.1}
    )
    assert updated == 2
    assert await repo.get_page_ocr_confidence_map(db_session, document_id=doc.id) == {
        1: 0.5,
        2: 0.7,
        3: 0.9,
    }


async def test_trust_status_updates_every_optional_field(db_session: AsyncSession) -> None:
    doc = await _doc(db_session, uuid4(), "a.pdf")
    owner, successor = uuid4(), uuid4()
    updated = await repo.update_document_trust_status(
        db_session,
        document_id=doc.id,
        trust_status="verified",
        review_status="approved",
        review_owner_id=owner,
        review_due_date=date(2026, 3, 1),
        expiry_date=date(2027, 1, 1),
        trust_level="high",
        quality_state="verified",
        quality_notes="ok",
        version_label="v2",
        review_date=date(2026, 2, 1),
        effective_date=date(2026, 1, 1),
        stale_after_days=90,
        superseded_by_document_id=successor,
    )
    assert updated is not None
    assert (updated.review_date, updated.effective_date) == (date(2026, 2, 1), date(2026, 1, 1))
    assert updated.stale_after_days == 90 and updated.superseded_by_document_id == successor
    assert updated.review_owner_id == owner and updated.version_label == "v2"
    assert (
        await repo.update_document_trust_status(
            db_session, document_id=uuid4(), trust_status="verified"
        )
        is None
    )


async def test_create_chunk_writes_language_aware_vector_on_postgres(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = await _doc(db_session, uuid4(), "a.pdf")
    seen: list[tuple[str, str]] = []

    def fake_expression(config: str, text: str) -> str:
        seen.append((config, text))
        return "'tsv'"

    monkeypatch.setattr(documents_module, "fts_vector_expression", fake_expression)
    monkeypatch.setattr(
        db_session, "get_bind", lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    chunk = await repo.create_document_chunk(
        db_session,
        document_id=doc.id,
        chunk_index=0,
        text="hallo welt",
        token_count=2,
        embedding_model="m",
        organization_id=doc.organization_id,
        fts_config="german",
    )
    assert seen == [("german", "hallo welt")]
    assert chunk.fts_config == "german" and chunk.organization_id == doc.organization_id
