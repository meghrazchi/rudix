from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.domains.chat.services.keyword_retrieval_service import KeywordRetrievalService

ORG = uuid4()


def row(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "document_organization_id": ORG,
        "chunk_id": uuid4(),
        "document_id": uuid4(),
        "text": "Sample chunk text",
        "page_number": 1,
        "section_path": None,
        "filename": "policy.pdf",
        "rank_score": 0.5,
        "chunk_level": 0,
        "parent_chunk_id": None,
        "parent_text": None,
    }
    base.update(kw)
    return base


def session(rows: list[dict[str, Any]]) -> AsyncMock:
    async def execute(stmt: Any) -> Any:
        result = MagicMock()
        result.mappings.return_value.all.return_value = rows
        return result

    mock = AsyncMock()
    mock.execute = execute
    return mock


async def search(rows: list[dict[str, Any]], **kw: Any) -> Any:
    return await KeywordRetrievalService().search_chunks(
        session=session(rows),
        query="policy retention",
        organization_id=ORG,
        document_ids=None,
        top_k=5,
        **kw,
    )


@pytest.mark.asyncio
async def test_index_version_arguments_are_exclusive() -> None:
    with pytest.raises(ValueError, match="either index_version or index_versions"):
        await search([], index_version="v1", index_versions=["v1"])


@pytest.mark.asyncio
async def test_empty_allow_list_fails_closed_without_querying() -> None:
    unused = AsyncMock()
    result = await KeywordRetrievalService().search_chunks(
        session=unused,
        query="policy",
        organization_id=ORG,
        document_ids=None,
        top_k=5,
        index_versions=[],
    )
    assert result.candidates == []
    unused.execute.assert_not_called()


@pytest.mark.asyncio
async def test_malformed_ids_and_foreign_rows_are_skipped() -> None:
    good_parent = uuid4()
    rows = [
        row(chunk_id="not-a-uuid"),
        row(document_id="not-a-uuid"),
        row(document_organization_id=uuid4()),
        row(chunk_organization_id=uuid4()),
        row(chunk_level=1, parent_chunk_id="garbage", parent_text="  parent  "),
        row(chunk_level=1, parent_chunk_id=str(good_parent), parent_text=None),
    ]
    result = await search(rows)
    assert len(result.candidates) == 2
    broken_parent, valid_parent = result.candidates
    assert broken_parent.parent_chunk_id is None and broken_parent.parent_text == "parent"
    assert valid_parent.parent_chunk_id == good_parent and valid_parent.parent_text is None
    assert broken_parent.chunk_level == 1
