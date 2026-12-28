"""Drive datetime parsing and folder paging; blank-chunk batches in graph extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from app.domains.connectors.providers.google_drive import adapter as drive_adapter
from app.domains.connectors.providers.google_drive.adapter import GoogleDriveConnectorAdapter
from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.providers.google_drive.normalizer import _parse_datetime
from app.domains.connectors.providers.google_drive.readers import Readers
from app.domains.graph.services import relation_extraction_service as relation_module
from app.domains.graph.services.entity_extraction_service import EntityExtractionService
from app.domains.graph.services.relation_extraction_service import RelationExtractionService
from app.models.enums import ExternalItemType

FOLDER = "application/vnd.google-apps.folder"
ORG = str(uuid4())
CONN = str(uuid4())


def test_parse_datetime_handles_missing_naive_and_invalid_values() -> None:
    before = datetime.now(UTC)
    assert _parse_datetime(None) >= before
    assert _parse_datetime("") >= before
    assert _parse_datetime("not-a-date") >= before
    naive = _parse_datetime("2024-06-01T10:00:00")
    assert naive == datetime(2024, 6, 1, 10, 0, tzinfo=UTC)
    zulu = _parse_datetime("2024-06-01T10:00:00.000Z")
    assert zulu == datetime(2024, 6, 1, 10, 0, tzinfo=UTC)


def _file(file_id: str, mime: str = "application/pdf") -> dict[str, Any]:
    return {
        "id": file_id,
        "name": f"{file_id}.bin",
        "mimeType": mime,
        "modifiedTime": "2024-06-01T10:00:00.000Z",
        "createdTime": "2024-01-01T10:00:00.000Z",
        "webViewLink": f"https://drive.example/{file_id}",
        "permissions": [],
    }


async def test_normalize_files_maps_folders_and_files_separately() -> None:
    items = await drive_adapter._normalize_files(
        [_file("d1", FOLDER), _file("f1")],
        Readers(DriveClient("t", timeout=1)),
        organization_id=ORG,
        connection_id=CONN,
        external_source_id=None,
    )
    assert [i.provider_item_id for i in items] == ["d1", "f1"]
    assert items[0].item_type == ExternalItemType.folder
    assert items[1].item_type == ExternalItemType.cloud_file


async def test_folder_scoped_listing_keeps_page_token_for_the_same_folder() -> None:
    adapter = GoogleDriveConnectorAdapter()
    listing = AsyncMock(return_value=([_file("sub", FOLDER), _file("f1")], "page-2"))
    with patch.object(DriveClient, "list_files", listing):
        page = await adapter.list_items(
            organization_id=ORG,
            connection_id=CONN,
            external_source_id=None,
            provider_source_id="root-folder",
            decrypted_credential={"access_token": "t"},
            cursor={"changes": "5", "scope": "root-folder"},
            page_size=50,
        )
    assert page.has_more is True
    assert page.next_cursor == {
        "changes": "5",
        "scope": "root-folder",
        "current_folder": "root-folder",
        "folder_queue": ["sub"],
        "page_token": "page-2",
    }
    assert [i.provider_item_id for i in page.items] == ["sub", "f1"]
    query = listing.await_args.kwargs["query"]
    assert query == "'root-folder' in parents and trashed = false"


# ── graph extraction: batches with only blank chunks never call the model ─────


async def test_entity_extraction_skips_blank_only_batches() -> None:
    provider = MagicMock()
    provider.complete = AsyncMock()
    with patch("app.domains.ai.providers.factory.default_provider_factory") as factory:
        factory.get_chat_provider.return_value = provider
        result = await EntityExtractionService(batch_size=2).extract_from_chunks(
            chunks=[(0, "   "), (1, "\n")], organization_id="org"
        )
    provider.complete.assert_not_awaited()
    assert result.entities == [] and result.total_chunks == 2 and result.batch_count == 1
    assert result.llm_errors == 0 and result.validation_errors == 0


async def test_relation_extraction_skips_blank_only_batches() -> None:
    provider = MagicMock()
    provider.complete = AsyncMock()
    with patch.object(relation_module, "default_provider_factory") as factory:
        factory.get_chat_provider.return_value = provider
        result = await RelationExtractionService(batch_size=2).extract_from_chunks(
            chunks=[(0, " "), (1, "")],
            entity_name_to_id={},
            entity_names_by_chunk={},
            organization_id="org",
        )
    provider.complete.assert_not_awaited()
    assert result.relations == [] and result.total_chunks == 2 and result.batch_count == 1
