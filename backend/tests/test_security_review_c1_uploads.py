"""Upload hardening found in the 1.0.0 security review (C1, R10-04).

- DOCX (ZIP) expansion limits on upload, connector ingestion, and before extraction;
- the fail-closed malware-scan policy applies to connector-ingested files as it does to the
  upload route.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from docx import Document as DocxDocument
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.metrics import registry
from app.domains.connectors.services.ingestion_bridge import ConnectorIngestionBridge
from app.domains.documents.services import archive_limits
from app.domains.documents.services.archive_limits import (
    ArchiveLimitError,
    check_zip_expansion,
)
from app.domains.documents.services.malware_scan import (
    MalwareScanResult,
    MalwareScanService,
    scan_error_is_bypassable,
)
from app.domains.documents.services.text_extraction import extract_text_sections
from app.domains.documents.services.upload_validation import validate_upload
from app.models.document import Document
from app.models.enums import DocumentStatus
from tests.test_connector_ingestion_bridge_f245 import _make_bridge_context

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _rejections(reason: str) -> float:
    value = registry.get_sample_value(
        "rudix_upload_archive_limit_rejections_total", {"reason": reason}
    )
    return float(value or 0.0)


def _zip(entries: list[tuple[str, bytes]]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return buffer.getvalue()


def _real_docx() -> bytes:
    document = DocxDocument()
    document.add_paragraph("Employees receive twenty days of annual leave.")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _entry_bomb() -> bytes:
    return _zip([("[Content_Types].xml", b"<Types/>"), ("word/document.xml", b"\0" * 4_000_000)])


def _validate(content: bytes) -> None:
    validate_upload(
        filename="report.docx",
        content_type=_DOCX_MIME,
        content=content,
        max_size_bytes=settings.max_upload_size_mb * 1024 * 1024,
    )


def test_a_real_docx_passes_every_check(tmp_path: Path) -> None:
    content = _real_docx()
    _validate(content)
    check_zip_expansion(content)
    path = tmp_path / "real.docx"
    path.write_bytes(content)
    sections = extract_text_sections(file_type="docx", content=path)
    assert "annual leave" in " ".join(section.text for section in sections)


def test_an_entry_with_a_bomb_ratio_is_refused_on_upload() -> None:
    before = _rejections("entry_ratio")
    with pytest.raises(ArchiveLimitError, match="expansion limits"):
        _validate(_entry_bomb())
    assert _rejections("entry_ratio") == before + 1


def test_a_total_beyond_the_ratio_bound_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # Many small entries, each below the per-entry check, that add up past the bound.
    monkeypatch.setattr(archive_limits, "EXPANSION_SLACK_BYTES", 0)
    content = _zip([(f"word/part{i}.xml", b"\0" * 900_000) for i in range(8)])
    before = _rejections("total")
    with pytest.raises(ArchiveLimitError):
        check_zip_expansion(content)
    assert _rejections("total") == before + 1


def test_the_absolute_total_cap_applies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_limits, "MAX_TOTAL_UNCOMPRESSED_BYTES", 1000)
    with pytest.raises(ArchiveLimitError):
        check_zip_expansion(_zip([("a.xml", b"x" * 2000)]))


def test_too_many_entries_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_limits, "MAX_ENTRIES", 5)
    before = _rejections("entries")
    with pytest.raises(ArchiveLimitError):
        check_zip_expansion(_zip([(f"p{i}.xml", b"x") for i in range(6)]))
    assert _rejections("entries") == before + 1


def test_unreadable_archives_are_left_to_extraction_on_upload() -> None:
    # As before 1.0.0: the upload is accepted and extraction fails it as malformed.
    _validate(b"PK\x03\x04not-a-zip")
    with pytest.raises(ArchiveLimitError, match="malformed docx file"):
        check_zip_expansion(b"PK\x03\x04not-a-zip")
    with pytest.raises(ValueError, match="malformed docx file"):
        extract_text_sections(file_type="docx", content=b"PK\x03\x04not-a-zip")


def test_a_missing_path_is_left_to_extraction() -> None:
    check_zip_expansion(Path("/nonexistent/c1.docx"), reject_unreadable=False)


def test_extraction_refuses_a_bomb_before_inflating(tmp_path: Path) -> None:
    path = tmp_path / "bomb.docx"
    path.write_bytes(_entry_bomb())
    with patch("app.domains.documents.services.text_extraction.DocxDocument") as docx_open:
        with pytest.raises(ArchiveLimitError):
            extract_text_sections(file_type="docx", content=path)
    docx_open.assert_not_called()


# --- connector ingestion bridge ---------------------------------------------------------


def _bridge(scan: MalwareScanResult) -> ConnectorIngestionBridge:
    service = MagicMock(spec=MalwareScanService)
    service.scan_bytes = AsyncMock(return_value=scan)
    return ConnectorIngestionBridge(malware_scan_service=service, duplicate_action="warn")


async def _ingest(
    db_session: AsyncSession,
    bridge: ConnectorIngestionBridge,
    *,
    content: bytes,
    filename: str,
    mime_type: str,
) -> object:
    ctx = await _make_bridge_context(db_session)
    storage = AsyncMock()
    with patch("app.domains.connectors.services.ingestion_bridge._upload_to_storage", storage):
        result = await bridge.ingest_item(
            db_session,
            external_item_id=ctx.external_item.id,
            organization_id=ctx.org_id,
            collection_id=None,
            sync_run_id=None,
            uploader_user_id=ctx.user_id,
            content=content,
            filename=filename,
            mime_type=mime_type,
            source_url=ctx.external_item.source_url,
            title=ctx.external_item.title,
            metadata={},
            sync_version=1,
        )
    result.storage_calls = storage.await_count  # type: ignore[attr-defined]
    return result


async def test_connector_docx_bomb_is_refused(db_session: AsyncSession) -> None:
    result = await _ingest(
        db_session,
        _bridge(MalwareScanResult(status="clean", scanner="clamav")),
        content=_entry_bomb(),
        filename="bomb.docx",
        mime_type=_DOCX_MIME,
    )
    assert result.status == DocumentStatus.unsupported  # type: ignore[attr-defined]
    assert result.error == "docx archive exceeds the expansion limits"  # type: ignore[attr-defined]
    assert result.storage_calls == 0  # type: ignore[attr-defined]


async def test_connector_file_is_not_stored_when_a_required_scan_fails(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "malware_scan_required", True)
    monkeypatch.setattr(settings, "malware_scan_bypass_on_unavailable", False)
    result = await _ingest(
        db_session,
        _bridge(MalwareScanResult(status="error", scanner="clamav", error_type="unavailable")),
        content=b"%PDF-1.7\nquarterly report",
        filename="report.pdf",
        mime_type="application/pdf",
    )
    assert result.status == DocumentStatus.failed  # type: ignore[attr-defined]
    assert result.document_id is None  # type: ignore[attr-defined]
    assert result.error == "malware scan unavailable"  # type: ignore[attr-defined]
    assert result.storage_calls == 0  # type: ignore[attr-defined]
    count = (await db_session.execute(select(func.count()).select_from(Document))).scalar_one()
    assert count == 0


async def test_connector_file_is_stored_when_the_scan_error_may_be_bypassed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "malware_scan_required", False)
    result = await _ingest(
        db_session,
        _bridge(MalwareScanResult(status="error", scanner="clamav", error_type="unavailable")),
        content=b"%PDF-1.7\nquarterly report",
        filename="report.pdf",
        mime_type="application/pdf",
    )
    assert result.status == DocumentStatus.pending_scan  # type: ignore[attr-defined]
    assert result.storage_calls == 1  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("required", "production", "bypass", "error_type", "expected"),
    [
        (False, True, False, "protocol", True),
        (True, True, True, "unavailable", False),
        (True, False, False, "unavailable", False),
        (True, False, True, "unavailable", True),
        (True, False, True, "timeout", True),
        (True, False, True, "protocol", False),
    ],
)
def test_scan_error_policy(
    monkeypatch: pytest.MonkeyPatch,
    required: bool,
    production: bool,
    bypass: bool,
    error_type: str,
    expected: bool,
) -> None:
    monkeypatch.setattr(settings, "malware_scan_required", required)
    monkeypatch.setattr(settings, "malware_scan_bypass_on_unavailable", bypass)
    monkeypatch.setattr(type(settings), "is_production", property(lambda _self: production))
    scan = MalwareScanResult(status="error", scanner="clamav", error_type=error_type)
    assert scan_error_is_bypassable(scan) is expected
