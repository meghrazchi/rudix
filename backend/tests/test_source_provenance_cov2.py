"""Coverage round 2: pure helpers and edge paths of SourceProvenanceService."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.services.source_provenance import SourceProvenanceService

svc = SourceProvenanceService


def test_build_metadata_snapshot_serialises_sync_time_and_defaults() -> None:
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    snap = svc.build_metadata_snapshot(
        provider_key="notion",
        provider_label="Notion",
        source_title="T",
        source_key="K",
        source_url="https://x",
        source_section=None,
        content_hash="h",
        sync_version=3,
        last_synced_at=when,
        trust_status="trusted",
    )
    assert snap["last_synced_at"] == when.isoformat()
    assert snap["acl_snapshot"] == {}
    none_time = svc.build_metadata_snapshot(
        provider_key="n",
        provider_label=None,
        source_title="T",
        source_key="K",
        source_url="u",
        source_section="s",
        content_hash="h",
        sync_version=1,
        last_synced_at=None,
        trust_status="stale",
        acl_snapshot={"a": 1},
    )
    assert none_time["last_synced_at"] is None and none_time["acl_snapshot"] == {"a": 1}


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((None, None, None), None),
        (("  ", "", None), None),
        (("Notion", None, None), "Notion"),
        (("Notion", "Page", None), "Notion · Page"),
        (("Notion", "Page", "KEY-1"), "Notion · Page (KEY-1)"),
    ],
)
def test_build_source_label(args: tuple[str | None, ...], expected: str | None) -> None:
    assert (
        svc.build_source_label(provider_label=args[0], source_title=args[1], source_key=args[2])
        == expected
    )


@pytest.mark.parametrize(
    ("locator", "metadata", "expected"),
    [
        ({"comment_id": " 7 "}, {}, "Comment 7"),
        ({}, {"attachment_id": "a1"}, "Attachment a1"),
        ({"field_name": "Status"}, {}, "Field Status"),
        ({"folder_id": "f"}, {}, "Folder f"),
        ({"page_number": 4}, {}, "Page 4"),
        ({"section": "Intro"}, {}, "Intro"),
        ({"comment_id": "  "}, {}, None),
        ({}, {}, None),
    ],
)
def test_source_section_labels(
    locator: dict[str, Any], metadata: dict[str, Any], expected: str | None
) -> None:
    assert svc._source_section(locator=locator, metadata=metadata) == expected


def _trust(**kw: Any) -> str:
    base: dict[str, Any] = {
        "connection_status": "active",
        "deleted_at": None,
        "source_document_status": "active",
        "source_document_content_hash": "h",
        "source_document_sync_version": 1,
        "external_item_content_hash": "h",
        "external_item_sync_version": 1,
        "metadata": {},
    }
    base.update(kw)
    return svc._trust_status(**base)


def test_trust_status_precedence() -> None:
    assert _trust() == "trusted"
    assert _trust(deleted_at=datetime.now(UTC)) == "deleted"
    assert _trust(connection_status="revoked") == "revoked"
    assert _trust(source_document_status="archived") == "deleted"
    assert _trust(metadata={"trust_status": " Revoked "}) == "revoked"
    assert _trust(metadata={"trust_status": "deleted"}) == "deleted"
    assert _trust(metadata={"trust_status": "stale"}) == "stale"
    assert _trust(external_item_sync_version=2) == "stale"
    assert _trust(metadata={"source_item_content_hash": "old"}) == "stale"
    assert _trust(metadata={"source_item_content_hash": "h"}) == "trusted"


@pytest.mark.asyncio
async def test_filter_active_chunks_edge_paths(db_session: AsyncSession) -> None:
    service = SourceProvenanceService()
    org = uuid4()
    assert await service.filter_active_chunks(db_session, organization_id=org, chunks=[]) == []
    no_uuid = [SimpleNamespace(document_id="not-a-uuid", chunk_id=None)]
    assert (
        await service.filter_active_chunks(db_session, organization_id=org, chunks=no_uuid)
        == no_uuid
    )
    gone = [SimpleNamespace(document_id=uuid4(), chunk_id=None)]
    assert await service.filter_active_chunks(db_session, organization_id=org, chunks=gone) == []


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _Session:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    async def execute(self, statement: Any) -> _Rows:
        return _Rows(self._rows)


@pytest.mark.asyncio
async def test_load_citation_details_skips_rows_without_chunk_and_empty_inputs() -> None:
    service = SourceProvenanceService()
    org = uuid4()
    assert (
        await service.load_citation_details(_Session([]), organization_id=org, chunk_ids=[]) == {}
    )  # type: ignore[arg-type]
    row = (None,) + (None,) * 25
    assert (
        await service.load_citation_details(
            _Session([row]),  # type: ignore[arg-type]
            organization_id=org,
            chunk_ids=[uuid4()],
        )
        == {}
    )
    assert (
        await service.load_citation_details_for_documents(
            _Session([]),  # type: ignore[arg-type]
            organization_id=org,
            document_ids=[],
        )
        == {}
    )


def test_build_locator_snapshot_carries_all_locator_fields() -> None:
    snap = svc.build_locator_snapshot(
        provider_key="jira",
        item_type="issue",
        provider_item_id="J-1",
        source_url="https://j/1",
        section_label="Desc",
        page_number=2,
        comment_id="c",
        attachment_id="a",
        field_name="f",
        folder_id="d",
    )
    assert snap["source_section"] == "Desc" and snap["page_number"] == 2
    assert snap["comment_id"] == "c" and snap["folder_id"] == "d"
