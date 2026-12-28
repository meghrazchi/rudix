"""Page results as JSON-ready values, exact in both directions (floats round-trip)."""

from __future__ import annotations

from dataclasses import astuple
from typing import Any

from app.domains.documents.extraction.models import (
    BoundingBox,
    ImageBlock,
    PageExtractionResult,
    TableBlock,
    TableCell,
    TextBlock,
    TextLine,
)
from app.domains.documents.extraction.pdf_engine import PageOutcome
from app.domains.documents.services.ocr_service import OcrPageResult


def encode_ocr_page(page: OcrPageResult) -> dict[str, Any]:
    return dict(vars(page))


def decode_ocr_page(data: dict[str, Any]) -> OcrPageResult:
    return OcrPageResult(**data)


def _box(box: BoundingBox | None) -> list[float] | None:
    return None if box is None else [box.x0, box.y0, box.x1, box.y1]


def _unbox(values: list[float] | None) -> BoundingBox | None:
    return None if values is None else BoundingBox(*values)


def _encode_table(table: TableBlock) -> dict[str, Any]:
    return {
        **vars(table),
        "cells": [astuple(cell) for cell in table.cells],
        "bbox": _box(table.bbox),
    }


def _decode_table(data: dict[str, Any]) -> TableBlock:
    values = {
        **data,
        "cells": tuple(TableCell(*cell) for cell in data["cells"]),
        "json_data": tuple(tuple(row) for row in data["json_data"]),
        "bbox": _unbox(data["bbox"]),
        "page_box": None if data["page_box"] is None else tuple(data["page_box"]),
        "row_boxes": tuple(tuple(box) for box in data["row_boxes"]),
    }
    return TableBlock(**values)


def _encode_text(block: TextBlock) -> dict[str, Any]:
    lines = [[line.text, *line.box] for line in block.lines]
    return {**vars(block), "bbox": _box(block.bbox), "lines": lines}


def _decode_text(data: dict[str, Any]) -> TextBlock:
    lines = tuple(TextLine(text, (x0, y0, x1, y1)) for text, x0, y0, x1, y1 in data["lines"])
    return TextBlock(**{**data, "bbox": _unbox(data["bbox"]), "lines": lines})


def encode_pdf_page(outcome: PageOutcome) -> dict[str, Any]:
    page, warning = outcome
    return {
        "warning": warning,
        "page": {
            **vars(page),
            "text_blocks": [_encode_text(b) for b in page.text_blocks],
            "table_blocks": [_encode_table(b) for b in page.table_blocks],
            "image_blocks": [{**vars(b), "bbox": _box(b.bbox)} for b in page.image_blocks],
        },
    }


def decode_pdf_page(data: dict[str, Any]) -> PageOutcome:
    page = data["page"]
    result = PageExtractionResult(
        **{
            **page,
            "text_blocks": [_decode_text(b) for b in page["text_blocks"]],
            "table_blocks": [_decode_table(b) for b in page["table_blocks"]],
            "image_blocks": [
                ImageBlock(**{**b, "bbox": _unbox(b["bbox"])}) for b in page["image_blocks"]
            ],
        }
    )
    return result, data["warning"]
