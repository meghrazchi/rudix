"""Build the view of one cited passage: its text, its page, and the marks on it.

The text of the chunk always carries the exact quote. For a PDF the page is drawn too and the
quote is looked up among the words of its text layer; a scanned page has none, and the stored
boxes of the chunk mark the area instead. Whatever cannot be placed is left unmarked.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_places import (
    ChunkPlace,
    load_chunk_pages,
    readable_page,
    section_label,
)
from app.clients import object_storage
from app.clients import object_storage_client as storage_client_module
from app.core.logging import get_logger
from app.domains.documents.schemas.passages import DocumentPassageResponse, PassagePageResponse
from app.domains.documents.services.page_render import (
    PageRenderer,
    PageRenderError,
    RenderedPage,
    quote_boxes,
)
from app.domains.documents.services.source_regions import (
    SourceRegion,
    locate_quote,
    parse_regions,
)
from app.domains.documents.services.text_anchor import CONTEXT_CHARS, PageSpan
from app.models.document import Document, DocumentChunk

logger = get_logger("documents.passage")
MAX_PAGES = 2
_renderer = PageRenderer()


async def _draw(document: Document, numbers: Sequence[int]) -> dict[int, RenderedPage]:
    """The drawn pages by number; empty when the file or the renderer is unavailable."""
    client: Any = storage_client_module.get_object_storage_client()
    if client is None:
        return {}
    try:
        stored = await object_storage.get_object(
            client, Bucket=document.storage_bucket, Key=document.storage_object_key
        )
        with tempfile.NamedTemporaryFile(suffix=".pdf") as file:
            try:
                async for data in stored.iter_chunks():
                    file.write(data)
            finally:
                await stored.close()
            file.flush()
            pages = await _renderer.render(Path(file.name), numbers)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, PageRenderError) else type(exc).__name__
        logger.warning(
            "document.passage.page_unavailable", document_id=str(document.id), reason=reason
        )
        return {}
    return {page.page_number: page for page in pages}


def _page(
    number: int,
    drawn: RenderedPage | None,
    boxes: Sequence[tuple[float, float, float, float]],
) -> PassagePageResponse:
    if drawn is None:
        return PassagePageResponse(page_number=number)
    return PassagePageResponse(
        page_number=number,
        image=f"data:image/jpeg;base64,{drawn.jpeg_base64}",
        width=drawn.width,
        height=drawn.height,
        boxes=list(boxes),
    )


def _marks(
    spans: Sequence[PageSpan], texts: dict[int, str], drawn: dict[int, RenderedPage]
) -> dict[int, list[tuple[float, float, float, float]]]:
    """Boxes of the quote on each page it touches; only when every page has its part."""
    marks = {}
    for span in spans:
        page, text = drawn.get(span.page_number), texts[span.page_number]
        marks[span.page_number] = quote_boxes(
            page.words if page is not None else (),
            text[span.start : span.end],
            before=text[max(0, span.start - CONTEXT_CHARS) : span.start],
            after=text[span.end : span.end + CONTEXT_CHARS],
        )
    return marks if all(marks.values()) else {}


async def build_passage(
    session: AsyncSession,
    *,
    document: Document,
    chunk: DocumentChunk,
    start: int | None,
    end: int | None,
) -> DocumentPassageResponse:
    """``start`` and ``end`` are the citation's offsets in the chunk text."""
    if start is None or end is None or not 0 <= start < end <= len(chunk.text):
        start = end = None
    page_number = readable_page(chunk.page_number, document.file_type)
    view = DocumentPassageResponse(
        document_id=str(document.id),
        chunk_id=str(chunk.id),
        filename=document.filename,
        file_type=document.file_type,
        page_number=page_number,
        page_count=document.page_count if page_number is not None else None,
        section=section_label(chunk.section_path),
        text=chunk.text,
        highlight_start=start,
        highlight_end=end,
    )
    if page_number is None:
        return view
    regions = tuple(parse_regions(getattr(chunk, "source_regions", None)))
    place = ChunkPlace(document.id, page_number, len(chunk.text), regions)
    pages = (await load_chunk_pages(session, [place])).get(place, [])
    # Everything is loaded; drawing the page can take a moment and needs no connection.
    await session.commit()
    spans = (
        locate_quote(
            pages,
            chunk_text=chunk.text,
            start=start,
            end=end,
            page_hint=page_number,
            regions=regions,
        )
        if start is not None and end is not None
        else []
    )
    numbers = [span.page_number for span in spans][:MAX_PAGES] or [page_number]
    drawn = await _draw(document, numbers)
    marks = _marks(spans[:MAX_PAGES], dict(pages), drawn)
    if marks:
        view.page_mark = "exact"
    elif start is not None:
        marks = _areas(regions, numbers, certain=bool(spans))
        if any(marks.values()) and drawn:
            view.page_mark = "area"
    view.page_number = numbers[0]
    view.pages = [_page(number, drawn.get(number), marks.get(number, [])) for number in numbers]
    return view


def _areas(
    regions: Sequence[SourceRegion], numbers: Sequence[int], *, certain: bool
) -> dict[int, list[tuple[float, float, float, float]]]:
    """Stored boxes of the chunk on ``numbers``. When the page of the quote is not certain, the
    boxes count only if the chunk stands on one page."""
    if not certain and len({region.page_number for region in regions}) != 1:
        return {}
    return {
        number: [box for region in regions if region.page_number == number for box in region.boxes]
        for number in numbers
    }
