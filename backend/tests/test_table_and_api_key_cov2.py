"""Low-confidence table fallback text and API key request validators."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domains.api_keys.schemas.api_keys import CreateApiKeyRequest, UpdateApiKeyRequest
from app.domains.documents.extraction.models import TableBlock, TableCell
from app.domains.documents.services import table_chunking_service as tcs


def _table(
    *, confidence: float, cells: tuple[TableCell, ...], caption: str | None = None
) -> TableBlock:
    return TableBlock(
        page_number=4,
        table_index=1,
        row_count=1,
        col_count=2,
        cells=cells,
        markdown="",
        json_data=(),
        caption=caption,
        confidence=confidence,
        extraction_engine="test",
        bbox=None,
    )


def test_low_confidence_table_falls_back_to_flat_text_with_section() -> None:
    cells = (
        TableCell(row=0, col=0, text="Item"),
        TableCell(row=0, col=1, text=""),
        TableCell(row=1, col=0, text="Qty"),
    )
    result = tcs.build_table_chunk(_table(confidence=0.1, cells=cells), section_context="Pricing")
    assert result.is_valid is False
    assert result.text == "[Table 2 on page 4]\nSection: Pricing\nItem | Qty"


def test_fallback_without_section_or_cell_text_is_just_the_header() -> None:
    table = _table(confidence=0.0, cells=(TableCell(row=0, col=0, text=""),))
    assert tcs._build_fallback_text(table, section_context=None) == "[Table 2 on page 4]"


def test_rows_to_markdown_handles_empty_and_ragged_rows() -> None:
    assert tcs._rows_to_markdown([]) == ""
    assert tcs._rows_to_markdown([[], []]) == ""
    assert tcs._rows_to_markdown([["A", "B"], ["1"]]) == "| A | B |\n| --- | --- |\n| 1 |  |"


def test_create_api_key_request_validators() -> None:
    request = CreateApiKeyRequest(name="  CI key  ", scopes=["documents:read", "documents:read"])
    assert request.name == "CI key"
    assert request.scopes == ["documents:read"]
    with pytest.raises(ValidationError, match="name must not be blank"):
        CreateApiKeyRequest(name="   ")
    with pytest.raises(ValidationError, match="unknown scopes"):
        CreateApiKeyRequest(name="x", scopes=["documents:read", "root:all"])


def test_update_api_key_request_validators() -> None:
    assert UpdateApiKeyRequest(name=" new ").name == "new"
    assert UpdateApiKeyRequest(name=None).name is None
    assert UpdateApiKeyRequest().name is None
    with pytest.raises(ValidationError, match="name must not be blank"):
        UpdateApiKeyRequest(name="   ")
