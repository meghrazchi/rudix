"""Coverage round 2: connector ingestion bridge validation, quota and update branches."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_connector_ingestion_bridge_f245 import (
    _DOCX_BYTES,
    _ENCRYPTED_PDF,
    _PDF_BYTES,
    _TXT_BYTES,
    _bridge,
    _clean_scan,
    _infected_scan,
    _ingest,
    _make_bridge_context,
    _mock_doc,
    _mock_src_doc,
)

from app.domains.connectors.services import ingestion_bridge as mod
from app.domains.documents.services.dlp_service import DlpScanResult
from app.domains.quota.schemas.quota_schemas import QuotaCheckResult
from app.models.document import Document
from app.models.enums import DocumentStatus, GraphExtractionStatus

_BRIDGE = "app.domains.connectors.services.ingestion_bridge"


@pytest.fixture(autouse=True)
def _no_data_scan_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    """The sessions here are mocks; tests/test_ai_scan_ingestion_r19_06.py has the policies."""
    from app.application.ai_security import gate

    monkeypatch.setattr(gate.data_scan, "enabled", AsyncMock(return_value=False))


def _quota(allowed: bool) -> QuotaCheckResult:
    return QuotaCheckResult(
        quota_type="storage_bytes",
        allowed=allowed,
        near_limit=False,
        over_soft_limit=not allowed,
        over_hard_limit=not allowed,
        current_value=10,
        effective_hard_limit=5 if not allowed else None,
        effective_soft_limit=None,
        reset_window="per_day",
        next_reset_at=None,
    )


# --------------------------------------------------------------- first ingest


@pytest.mark.asyncio
async def test_ingest_uses_filename_extension_when_mime_is_generic(
    db_session: AsyncSession,
) -> None:
    ctx = await _make_bridge_context(db_session)
    result = await _ingest(
        db_session,
        ctx,
        _bridge(_clean_scan()),
        content=_PDF_BYTES,
        filename="report.pdf",
        mime_type="application/octet-stream",
    )
    assert result.status == DocumentStatus.pending_scan
    assert result.document_id is not None


@pytest.mark.asyncio
async def test_ingest_rejects_oversized_content(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = await _make_bridge_context(db_session)
    monkeypatch.setattr(mod, "_MAX_FILE_SIZE_BYTES", 5)
    result = await _ingest(db_session, ctx, _bridge(), content=_TXT_BYTES, mime_type="text/plain")
    assert result.status == DocumentStatus.unsupported
    assert result.document_id is None and "exceeds 5 byte limit" in (result.error or "")


@pytest.mark.asyncio
async def test_ingest_stops_when_storage_quota_is_exhausted(db_session: AsyncSession) -> None:
    ctx = await _make_bridge_context(db_session)
    with patch(f"{_BRIDGE}.check_quota", new=AsyncMock(return_value=_quota(False))):
        result = await _ingest(
            db_session, ctx, _bridge(), content=_TXT_BYTES, mime_type="text/plain"
        )
    assert result.status == DocumentStatus.failed
    assert result.document_id is None
    assert "storage" in (result.error or "").lower()


@pytest.mark.asyncio
async def test_upsert_source_document_updates_existing_row(db_session: AsyncSession) -> None:
    ctx = await _make_bridge_context(db_session)
    bridge = _bridge()
    doc = Document(
        organization_id=ctx.org_id,
        uploaded_by_user_id=ctx.user_id,
        filename="a.txt",
        file_type="txt",
        storage_bucket="documents",
        storage_object_key=f"k/{uuid4()}.txt",
        status="indexed",
    )
    db_session.add(doc)
    await db_session.flush()
    kwargs: dict[str, Any] = {
        "external_item_id": ctx.external_item.id,
        "document_id": doc.id,
        "organization_id": ctx.org_id,
        "collection_id": None,
        "sync_run_id": None,
    }
    first = await bridge._upsert_source_document(
        db_session, content_hash="a" * 64, sync_version=1, **kwargs
    )
    second = await bridge._upsert_source_document(
        db_session, content_hash="b" * 64, sync_version=2, **kwargs
    )
    assert second.id == first.id
    assert second.content_hash == "b" * 64 and second.sync_version == 2


# --------------------------------------------------------------- re-ingest


def _session_with(doc: Any) -> Any:
    holder = MagicMock()
    holder.scalar_one_or_none = MagicMock(return_value=doc)
    session = AsyncMock()
    session.execute = AsyncMock(return_value=holder)
    session.flush = AsyncMock()
    session.refresh = AsyncMock()
    return session


async def _reingest(
    bridge: Any,
    session: Any,
    src_doc: Any,
    *,
    content: bytes,
    filename: str = "page.txt",
    mime_type: str = "text/plain",
    collection_id: Any = None,
    sync_run_id: Any = None,
) -> mod.IngestionResult:
    with patch.object(bridge, "_upsert_source_reference", new=AsyncMock()):
        return await bridge._reingest_existing_item(
            session,
            existing_src=src_doc,
            external_item_id=src_doc.external_item_id,
            organization_id=uuid4(),
            collection_id=collection_id,
            sync_run_id=sync_run_id,
            uploader_user_id=uuid4(),
            content=content,
            filename=filename,
            mime_type=mime_type,
            source_url="https://example.com/p",
            title="T",
            metadata={},
            sync_version=7,
        )


def _src(content_hash: str = "a" * 64) -> Any:
    return _mock_src_doc(ext_item_id=uuid4(), doc_id=uuid4(), checksum=content_hash)


@pytest.mark.asyncio
async def test_reingest_rejects_unsupported_inputs() -> None:
    bridge = _bridge()
    session = _session_with(None)
    src = _src()

    bad_mime = await _reingest(
        bridge, session, src, content=b"x", filename="p.html", mime_type="text/html"
    )
    assert bad_mime.status == DocumentStatus.unsupported
    assert "unsupported mime type on update" in (bad_mime.error or "")
    assert bad_mime.document_id == src.document_id

    empty = await _reingest(bridge, session, src, content=b"")
    assert empty.error == "empty or oversized file on update"

    bad_magic = await _reingest(
        bridge, session, src, content=b"not a pdf", filename="a.pdf", mime_type="application/pdf"
    )
    assert "magic bytes mismatch on update" in (bad_magic.error or "")

    encrypted = await _reingest(
        bridge,
        session,
        src,
        content=_ENCRYPTED_PDF,
        filename="a.pdf",
        mime_type="application/octet-stream",
    )
    assert encrypted.error == "encrypted/password-protected PDF not supported on update"


@pytest.mark.asyncio
async def test_reingest_unchanged_bytes_retags_collection() -> None:
    content = b"same bytes"
    src = _src(hashlib.sha256(content).hexdigest())
    collection = uuid4()
    run = uuid4()
    result = await _reingest(
        _bridge(),
        _session_with(None),
        src,
        content=content,
        collection_id=collection,
        sync_run_id=run,
    )
    assert result.status == DocumentStatus.skipped and result.is_duplicate
    assert src.collection_id == collection and src.sync_run_id == run


@pytest.mark.asyncio
async def test_reingest_infected_and_dlp_blocked_documents_are_not_uploaded() -> None:
    src = _src()
    doc = _mock_doc(doc_id=src.document_id, checksum="a" * 64)
    upload = AsyncMock()
    with (
        patch(f"{_BRIDGE}._upload_to_storage", new=upload),
        patch(f"{_BRIDGE}.create_document_version", new=AsyncMock()),
    ):
        infected = await _reingest(
            _bridge(_infected_scan()),
            _session_with(doc),
            src,
            content=b"new text",
            collection_id=uuid4(),
        )
        assert infected.status == DocumentStatus.infected
        assert doc.graph_extraction_status == GraphExtractionStatus.skipped.value
        assert doc.graph_extraction_run_id is None

        blocked_doc = _mock_doc(doc_id=src.document_id, checksum="a" * 64)
        findings = DlpScanResult(action="quarantine", total_findings=1)
        with patch(f"{_BRIDGE}._run_dlp", return_value=findings):
            blocked = await _reingest(
                _bridge(), _session_with(blocked_doc), src, content=b"ssn 123-45-6789"
            )
    assert blocked.status == DocumentStatus.blocked
    assert blocked_doc.status == DocumentStatus.blocked.value
    upload.assert_not_called()


@pytest.mark.asyncio
async def test_reingest_storage_quota_and_upload_failures() -> None:
    src = _src()
    session = _session_with(_mock_doc(doc_id=src.document_id, checksum="a" * 64))
    with patch(f"{_BRIDGE}.check_quota", new=AsyncMock(return_value=_quota(False))):
        denied = await _reingest(_bridge(), session, src, content=b"fresh bytes")
    assert denied.status == DocumentStatus.failed
    assert denied.error == "storage plan limit exceeded"

    with (
        patch(f"{_BRIDGE}.check_quota", new=AsyncMock(return_value=_quota(True))),
        patch(f"{_BRIDGE}._upload_to_storage", new=AsyncMock(side_effect=RuntimeError("s3"))),
    ):
        failed = await _reingest(_bridge(), session, src, content=b"fresh bytes")
    assert failed.status == DocumentStatus.failed
    assert failed.error == "storage upload failed on update: s3"


@pytest.mark.asyncio
async def test_reingest_recreates_document_when_link_was_deleted() -> None:
    src = _src()
    bridge = _bridge()
    new_doc = SimpleNamespace(id=uuid4())
    create = AsyncMock(return_value=new_doc)
    collection = uuid4()
    with (
        patch(f"{_BRIDGE}.check_quota", new=AsyncMock(return_value=_quota(True))),
        patch(f"{_BRIDGE}._upload_to_storage", new=AsyncMock()),
        patch(f"{_BRIDGE}.increment_quota_usage", new=AsyncMock()),
        patch.object(bridge, "_create_document", new=create),
    ):
        result = await _reingest(
            bridge, _session_with(None), src, content=b"fresh bytes", collection_id=collection
        )
    assert result.document_id == new_doc.id and src.document_id == new_doc.id
    assert result.status == DocumentStatus.pending_scan
    assert create.await_args.kwargs["storage_bucket"] == "documents"
    assert src.collection_id == collection


# --------------------------------------------------------------- helpers


def test_safe_filename_blank_and_text_extraction() -> None:
    assert mod._safe_filename("  \x00 ", "pdf") == "connector_file.pdf"
    assert mod._extract_text_for_dlp(b"abc", "txt") == "abc"
    assert mod._extract_text_for_dlp(b"%PDF", "pdf") == ""
    assert mod._extract_text_for_dlp(_DOCX_BYTES, "docx") == ""


@pytest.mark.asyncio
async def test_upload_to_storage_requires_client_and_puts_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.clients import object_storage_client

    monkeypatch.setattr(object_storage_client, "get_object_storage_client", lambda: None)
    with pytest.raises(RuntimeError, match="object storage client is not configured"):
        await mod._upload_to_storage("documents", "k", b"abc", "text/plain")

    client = MagicMock()
    monkeypatch.setattr(object_storage_client, "get_object_storage_client", lambda: client)
    await mod._upload_to_storage("documents", "k", b"abc", "text/plain")
    kwargs = client.put_object.call_args.kwargs
    assert kwargs["Bucket"] == "documents" and kwargs["Key"] == "k"
    assert kwargs["ContentLength"] == 3 and kwargs["ContentType"] == "text/plain"
    assert kwargs["Body"].read() == b"abc"
