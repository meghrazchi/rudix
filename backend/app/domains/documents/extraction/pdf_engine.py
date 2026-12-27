from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import fitz  # type: ignore[import-untyped]

from app.domains.documents.extraction.models import (
    BoundingBox,
    DocumentProfile,
    ExtractionResult,
    ImageBlock,
    PageExtractionResult,
    PageSummary,
    TableBlock,
    TableCell,
    TextBlock,
    TextLine,
)
from app.domains.documents.extraction.pdf_classifier import classify_document_profile
from app.domains.documents.extraction.pdf_tables import (
    find_aligned_tables,
    is_drawing,
    page_fraction,
    tidy,
)
from app.domains.documents.services.text_extraction import DocumentSource

_ENGINE_NAME = "pymupdf"
_TABLE_OVERLAP_THRESHOLD = 0.60

# A page and the warning its failed extraction adds to the document (None when it succeeded).
PageOutcome = tuple[PageExtractionResult, str | None]


class PdfExtractionStream:
    """Page-by-page PDF extraction from bytes or a file path (R06-02).

    ``pages()`` yields one ``PageExtractionResult`` at a time and keeps only a
    ``PageSummary`` of each, so ``result()`` (profile, totals, snapshot) does not hold
    the content of every page. PyMuPDF loads pages of a file-backed document on demand.
    """

    def __init__(
        self,
        source: DocumentSource,
        *,
        min_chars_per_page: int = 30,
        max_pages: int | None = None,
        enable_table_extraction: bool = True,
        enable_image_extraction: bool = True,
        aligned_tables: bool = False,
    ) -> None:
        self._started_at = time.monotonic()
        self._min_chars_per_page = min_chars_per_page
        self._max_pages = max_pages
        self._enable_tables = enable_table_extraction
        self._enable_images = enable_image_extraction
        self._aligned_tables = aligned_tables
        self._summaries: list[PageSummary] = []
        self._warnings: list[str] = []
        try:
            if isinstance(source, Path):
                self._doc = fitz.open(source)
            else:
                self._doc = fitz.open(stream=source, filetype="pdf")
        except Exception as exc:
            raise ValueError(f"malformed or corrupted PDF: {exc}") from exc
        self._encrypted = bool(self._doc.is_encrypted and self._doc.needs_pass)
        self._page_count = int(self._doc.page_count)

    @property
    def early_profile(self) -> DocumentProfile | None:
        """``encrypted`` when no page can be read; known before any page is extracted."""
        return DocumentProfile.encrypted if self._encrypted else None

    def pages(self) -> Iterator[PageExtractionResult]:
        if self._encrypted:
            return
        pages_to_process = self._page_count
        if self._max_pages is not None:
            pages_to_process = min(self._page_count, self._max_pages)
            if pages_to_process < self._page_count:
                self._warnings.append(
                    f"Only {pages_to_process} of {self._page_count} pages extracted "
                    f"(limit: {self._max_pages})"
                )
        for page_result, warning in self._page_results(pages_to_process):
            if warning is not None:
                self._warnings.append(warning)
            self._summaries.append(page_result.summary())
            yield page_result

    def _page_results(self, count: int) -> Iterator[PageOutcome]:
        """The first ``count`` pages in order (the page worker stream overrides this)."""
        for page_number in range(1, count + 1):
            yield self.extract_page(page_number)

    def extract_page(self, page_number: int) -> PageOutcome:
        """One page and its document-level warning, set when the extraction failed."""
        try:
            page_result = _extract_page(
                self._doc[page_number - 1],
                page_number=page_number,
                min_chars_per_page=self._min_chars_per_page,
                enable_table_extraction=self._enable_tables,
                enable_image_extraction=self._enable_images,
                aligned_tables=self._aligned_tables,
            )
        except Exception as exc:
            return failed_page_outcome(page_number, str(exc))
        return page_result, None

    def result(self) -> ExtractionResult:
        """Profile, totals, and page summaries of the pages yielded so far."""
        duration_ms = int((time.monotonic() - self._started_at) * 1000)
        if self._encrypted:
            return ExtractionResult(
                document_profile=DocumentProfile.encrypted,
                page_count=self._page_count,
                pages=[],
                total_text_blocks=0,
                total_table_blocks=0,
                total_image_blocks=0,
                warnings=["Document is password-protected and cannot be extracted"],
                extraction_engine=_ENGINE_NAME,
                extraction_confidence=0.0,
                duration_ms=duration_ms,
                is_encrypted=True,
            )
        summaries = self._summaries
        usable_pages = sum(1 for p in summaries if p.char_count > 0 or p.image_block_count > 0)
        return ExtractionResult(
            document_profile=classify_document_profile(
                summaries, min_chars_per_page=self._min_chars_per_page
            ),
            page_count=self._page_count,
            pages=[],
            total_text_blocks=sum(p.text_block_count for p in summaries),
            total_table_blocks=sum(p.table_block_count for p in summaries),
            total_image_blocks=sum(p.image_block_count for p in summaries),
            warnings=list(self._warnings),
            extraction_engine=_ENGINE_NAME,
            extraction_confidence=usable_pages / len(summaries) if summaries else 0.0,
            duration_ms=duration_ms,
            page_summaries=list(summaries),
        )

    def close(self) -> None:
        self._doc.close()

    def __enter__(self) -> PdfExtractionStream:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def extract_pdf(
    content: DocumentSource,
    *,
    min_chars_per_page: int = 30,
    max_pages: int | None = None,
    enable_table_extraction: bool = True,
    enable_image_extraction: bool = True,
) -> ExtractionResult:
    """Whole-document extraction (every page in ``pages``), built on the stream."""
    with PdfExtractionStream(
        content,
        min_chars_per_page=min_chars_per_page,
        max_pages=max_pages,
        enable_table_extraction=enable_table_extraction,
        enable_image_extraction=enable_image_extraction,
    ) as stream:
        pages = list(stream.pages())
        result = stream.result()
    if not result.is_encrypted:
        result.pages = pages
        result.page_summaries = None
    return result


def _extract_page(
    page: fitz.Page,
    *,
    page_number: int,
    min_chars_per_page: int,
    enable_table_extraction: bool,
    enable_image_extraction: bool,
    aligned_tables: bool = False,
) -> PageExtractionResult:
    warnings: list[str] = []
    page_rect = page.rect
    page_area = (
        page_rect.width * page_rect.height if page_rect.width > 0 and page_rect.height > 0 else 1.0
    )

    table_blocks: list[TableBlock] = []
    table_bboxes: list[fitz.Rect] = []
    if enable_table_extraction:
        table_blocks, table_bboxes, table_warnings = _extract_tables(page, page_number)
        warnings.extend(table_warnings)
        if aligned_tables:
            kept = [
                (tidy(table), box)
                for table, box in zip(table_blocks, table_bboxes, strict=True)
                if not is_drawing(table)
            ]
            table_blocks = [table for table, _ in kept]
            table_bboxes = [box for _, box in kept]
            for table in find_aligned_tables(page, page_number, table_bboxes, len(table_blocks)):
                table_blocks.append(table)
                assert table.bbox is not None
                box = table.bbox
                table_bboxes.append(fitz.Rect(box.x0, box.y0, box.x1, box.y1))

    image_blocks: list[ImageBlock] = []
    image_area = 0.0
    if enable_image_extraction:
        image_blocks, image_area = _extract_images(page, page_number)

    text_blocks, total_chars, text_area = _extract_text_blocks(
        page, page_number, excluded_rects=table_bboxes, by_line=aligned_tables
    )

    table_char_count = sum(len(cell.text) for tb in table_blocks for cell in tb.cells)
    char_count = total_chars + table_char_count

    text_coverage_ratio = min(1.0, text_area / page_area)
    image_coverage_ratio = min(1.0, image_area / page_area)
    requires_ocr = char_count < min_chars_per_page

    return PageExtractionResult(
        page_number=page_number,
        text_blocks=text_blocks,
        table_blocks=table_blocks,
        image_blocks=image_blocks,
        char_count=char_count,
        page_width=page_rect.width,
        page_height=page_rect.height,
        text_coverage_ratio=text_coverage_ratio,
        image_coverage_ratio=image_coverage_ratio,
        requires_ocr=requires_ocr,
        warnings=warnings,
    )


RawBlock = tuple[float, float, float, float, str, int, int]


def text_blocks_of(page: fitz.Page) -> list[RawBlock]:
    """The text blocks of ``page.get_text("blocks")``, built from ``get_text("dict")``.

    Same flags, text (lines joined, each ending in a newline), and block bbox. PyMuPDF
    1.28's C ``extractBLOCKS`` keeps the Python objects it returns alive, so a page-by-page
    extraction of a long PDF would still grow with the document's text (R06-02); the dict
    path frees them.
    """
    return [block for block, _ in _blocks_with_lines(page)]


def _blocks_with_lines(page: fitz.Page) -> list[tuple[RawBlock, tuple[TextLine, ...]]]:
    data = page.get_text("dict", flags=fitz.TEXTFLAGS_BLOCKS)
    blocks: list[tuple[RawBlock, tuple[TextLine, ...]]] = []
    for block_no, block in enumerate(data.get("blocks", [])):
        if block.get("type") != 0:
            continue
        texts: list[str] = []
        lines: list[TextLine] = []
        for line in block.get("lines", []):
            text = "".join(span.get("text", "") for span in line.get("spans", []))
            texts.append(text if text.endswith("\n") else text + "\n")
            if text.strip() and "bbox" in line:
                lines.append(TextLine(text.strip(), page_fraction(page, line["bbox"])))
        x0, y0, x1, y1 = block["bbox"]
        blocks.append(((x0, y0, x1, y1, "".join(texts), block_no, 0), tuple(lines)))
    return blocks


def _extract_text_blocks(
    page: fitz.Page,
    page_number: int,
    *,
    excluded_rects: list[fitz.Rect],
    by_line: bool = False,
) -> tuple[list[TextBlock], int, float]:
    """``by_line`` splits a block that stands partly in a table; otherwise it is kept or
    left out as a whole, as the docproc engine does."""
    text_blocks: list[TextBlock] = []
    total_chars = 0
    text_area = 0.0

    for block, lines in _blocks_with_lines(page):
        x0, y0, x1, y1, text, _block_no, _type = block
        normalized = text.strip()
        if not normalized:
            continue

        block_rect = fitz.Rect(x0, y0, x1, y1)
        if by_line and any(block_rect.intersects(rect) for rect in excluded_rects):
            lines = tuple(line for line in lines if not _in_table(page, line, excluded_rects))
            normalized = "\n".join(line.text for line in lines)
            if not normalized:
                continue
        elif _is_substantially_covered(block_rect, excluded_rects):
            continue

        text_blocks.append(
            TextBlock(
                page_number=page_number,
                text=normalized,
                bbox=BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1),
                block_type="text",
                confidence=1.0,
                lines=lines,
            )
        )
        total_chars += len(normalized)
        text_area += block_rect.get_area()

    return text_blocks, total_chars, text_area


def _in_table(page: fitz.Page, line: TextLine, tables: list[fitz.Rect]) -> bool:
    x, y = (line.box[0] + line.box[2]) / 2, (line.box[1] + line.box[3]) / 2
    for rect in tables:
        x0, y0, x1, y1 = page_fraction(page, rect)
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def _extract_tables(
    page: fitz.Page,
    page_number: int,
) -> tuple[list[TableBlock], list[fitz.Rect], list[str]]:
    warnings: list[str] = []
    table_blocks: list[TableBlock] = []
    table_bboxes: list[fitz.Rect] = []

    try:
        table_finder = page.find_tables()
        for table_idx, table in enumerate(table_finder.tables):
            try:
                extracted = table.extract()
                if not extracted:
                    continue

                rows = len(extracted)
                cols = max((len(row) for row in extracted), default=0)
                if rows == 0 or cols == 0:
                    continue

                cells: list[TableCell] = []
                json_rows: list[tuple[str, ...]] = []
                for r_idx, row in enumerate(extracted):
                    row_cells: list[str] = []
                    for c_idx, cell_val in enumerate(row):
                        cell_text = (cell_val or "").strip()
                        cells.append(TableCell(row=r_idx, col=c_idx, text=cell_text))
                        row_cells.append(cell_text)
                    json_rows.append(tuple(row_cells))

                markdown = _rows_to_markdown(extracted)
                bbox_rect = fitz.Rect(table.bbox)
                table_bboxes.append(bbox_rect)

                table_blocks.append(
                    TableBlock(
                        page_number=page_number,
                        table_index=table_idx,
                        row_count=rows,
                        col_count=cols,
                        cells=tuple(cells),
                        markdown=markdown,
                        json_data=tuple(json_rows),
                        caption=None,
                        confidence=0.9,
                        extraction_engine=_ENGINE_NAME,
                        bbox=BoundingBox(*table.bbox),
                        page_box=page_fraction(page, table.bbox),
                        row_boxes=tuple(
                            page_fraction(page, row.bbox) for row in getattr(table, "rows", [])
                        ),
                    )
                )
            except Exception as exc:
                warnings.append(f"Table {table_idx + 1} on page {page_number} failed: {exc}")
    except AttributeError:
        warnings.append(
            f"Table extraction unavailable on page {page_number} "
            "(PyMuPDF version may not support find_tables)"
        )
    except Exception as exc:
        warnings.append(f"Table extraction failed on page {page_number}: {exc}")

    return table_blocks, table_bboxes, warnings


def _extract_images(
    page: fitz.Page,
    page_number: int,
) -> tuple[list[ImageBlock], float]:
    image_blocks: list[ImageBlock] = []
    total_image_area = 0.0

    try:
        images = page.get_images(full=True)
        for img_info in images:
            bbox: BoundingBox | None = None
            try:
                raw_bbox = page.get_image_bbox(img_info)
                if isinstance(raw_bbox, fitz.Rect) and not raw_bbox.is_empty:
                    bbox = BoundingBox(
                        x0=raw_bbox.x0,
                        y0=raw_bbox.y0,
                        x1=raw_bbox.x1,
                        y1=raw_bbox.y1,
                    )
                    total_image_area += raw_bbox.get_area()
            except Exception:
                pass

            image_blocks.append(
                ImageBlock(
                    page_number=page_number,
                    block_type="image",
                    bbox=bbox,
                    caption=None,
                    confidence=0.95 if bbox is not None else 0.5,
                )
            )
    except Exception:
        pass

    return image_blocks, total_image_area


def _rows_to_markdown(rows: list[list[str | None]]) -> str:
    if not rows:
        return ""

    normalized: list[list[str]] = [[str(cell or "").strip() for cell in row] for row in rows]
    col_count = max((len(row) for row in normalized), default=0)
    if col_count == 0:
        return ""

    padded = [row + [""] * (col_count - len(row)) for row in normalized]
    lines: list[str] = []
    header = padded[0]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join("---" for _ in header) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _is_substantially_covered(
    block_rect: fitz.Rect,
    excluded_rects: list[fitz.Rect],
    threshold: float = _TABLE_OVERLAP_THRESHOLD,
) -> bool:
    block_area = block_rect.get_area()
    if block_area <= 0:
        return False
    for excl in excluded_rects:
        intersection = block_rect & excl
        if not intersection.is_empty:
            if intersection.get_area() / block_area >= threshold:
                return True
    return False


def failed_page_outcome(page_number: int, reason: str) -> PageOutcome:
    warning = f"Page {page_number} extraction failed: {reason}"
    return _empty_page_result(page_number, warning=warning), warning


def _empty_page_result(page_number: int, *, warning: str) -> PageExtractionResult:
    return PageExtractionResult(
        page_number=page_number,
        text_blocks=[],
        table_blocks=[],
        image_blocks=[],
        char_count=0,
        page_width=0.0,
        page_height=0.0,
        text_coverage_ratio=0.0,
        image_coverage_ratio=0.0,
        requires_ocr=True,
        warnings=[warning],
    )
