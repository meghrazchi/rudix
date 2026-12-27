"""The page or section a citation points at, from the stored pages of its document.

A chunk can span several pages but stores one number, the page most of it is on, so a quote
near its end was cited with the wrong page. Only PDFs have pages: the ``page_number`` of text
files and DOCX counts segments and paragraphs, which no reader can look up.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.chat_values import _parse_uuid_or_none
from app.domains.documents.services.source_regions import (
    SourceRegion,
    locate_quote,
    parse_regions,
)
from app.models.document import Document, DocumentChunk, DocumentPage

# Pages looked at on each side of the chunk's own page.
PAGE_WINDOW = 12
_PAGED_FILE_TYPE = "pdf"
_WITHOUT_PAGES = (".docx", ".txt")


def readable_page(page_number: int | None, file_type: str | None) -> int | None:
    """``page_number`` when the file has pages a reader can turn to."""
    return page_number if file_type == _PAGED_FILE_TYPE else None


def stored_page(page_number: int | None, filename: str | None) -> int | None:
    """The page of a stored citation; older ones carry paragraph numbers of text files."""
    if filename is not None and filename.lower().endswith(_WITHOUT_PAGES):
        return None
    return page_number


def section_label(section_path: str | None) -> str | None:
    """A heading path worth showing; ``page:3`` paths repeat the page number."""
    path = (section_path or "").strip()
    return None if not path or path.startswith("page:") else path


def pages_around(sizes: Mapping[int, int], page: int, chars: int) -> list[int]:
    """The pages a chunk of ``chars`` characters on ``page`` can touch, in order."""
    wanted = [page] if page in sizes else []
    for step in (-1, 1):
        covered, number = 0, page + step
        while number in sizes and covered < chars:
            wanted.append(number)
            covered += sizes[number]
            number += step
    return sorted(wanted)


@dataclass(frozen=True)
class ChunkPlace:
    """What is stored about where a chunk of a PDF stands."""

    document_id: UUID
    page_number: int
    chars: int
    regions: tuple[SourceRegion, ...] = ()


def region_columns() -> list[Any]:
    """``document_chunks.source_regions`` when this version of the schema has it."""
    column = getattr(DocumentChunk, "source_regions", None)
    return [] if column is None else [column.label("source_regions")]


async def load_chunk_pages(
    session: AsyncSession, places: Sequence[ChunkPlace]
) -> dict[ChunkPlace, list[tuple[int, str]]]:
    """Texts of the pages each chunk can touch, in at most two queries for all chunks."""
    wanted = {place: {region.page_number for region in place.regions} for place in places}
    unknown = [place for place in wanted if not place.regions]
    if unknown:
        rows = await session.execute(
            select(
                DocumentPage.document_id, DocumentPage.page_number, DocumentPage.char_count
            ).where(
                or_(
                    *(
                        and_(
                            DocumentPage.document_id == place.document_id,
                            DocumentPage.page_number.between(
                                place.page_number - PAGE_WINDOW, place.page_number + PAGE_WINDOW
                            ),
                        )
                        for place in unknown
                    )
                )
            )
        )
        sizes: dict[UUID, dict[int, int]] = {}
        for document_id, number, count in rows.all():
            sizes.setdefault(document_id, {})[number] = count
        for place in unknown:
            known = sizes.get(place.document_id, {})
            wanted[place].update(pages_around(known, place.page_number, place.chars))
    by_document: dict[UUID, set[int]] = {}
    for place, numbers in wanted.items():
        by_document.setdefault(place.document_id, set()).update(numbers)
    conditions = [
        and_(DocumentPage.document_id == document_id, DocumentPage.page_number.in_(numbers))
        for document_id, numbers in by_document.items()
        if numbers
    ]
    if not conditions:
        return {}
    text_rows = await session.execute(
        select(DocumentPage.document_id, DocumentPage.page_number, DocumentPage.text).where(
            or_(*conditions)
        )
    )
    texts = {(document_id, number): text for document_id, number, text in text_rows.all()}
    return {
        place: [
            (number, texts[place.document_id, number])
            for number in sorted(numbers)
            if (place.document_id, number) in texts
        ]
        for place, numbers in wanted.items()
    }


async def with_places(
    session: AsyncSession,
    *,
    organization_id: UUID,
    citations: Sequence[ChatCitationResponse],
) -> list[ChatCitationResponse]:
    """``citations`` with the page the quote is on, or the section where there are no pages.

    Reads only documents of the organization. A quote whose page is not certain keeps the page
    of its chunk.
    """
    chunk_ids = {
        chunk_id for c in citations if (chunk_id := _parse_uuid_or_none(c.chunk_id)) is not None
    }
    if not chunk_ids:
        return list(citations)
    rows = await session.execute(
        select(
            DocumentChunk.id,
            DocumentChunk.text,
            DocumentChunk.page_number,
            DocumentChunk.section_path,
            DocumentChunk.document_id,
            Document.file_type,
            *region_columns(),
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(
            DocumentChunk.id.in_(chunk_ids),
            Document.organization_id == organization_id,
        )
    )
    chunks = {str(row.id): row for row in rows.all()}
    places = {
        chunk_id: ChunkPlace(
            document_id=row.document_id,
            page_number=row.page_number,
            chars=len(row.text),
            regions=tuple(parse_regions(getattr(row, "source_regions", None))),
        )
        for chunk_id, row in chunks.items()
        if readable_page(row.page_number, row.file_type) is not None
    }
    pages = await load_chunk_pages(session, list(places.values()))
    placed: list[ChatCitationResponse] = []
    for citation in citations:
        chunk = chunks.get(citation.chunk_id)
        if chunk is None:
            placed.append(citation)
            continue
        place = places.get(citation.chunk_id)
        page = place.page_number if place is not None else None
        start, end = citation.start_offset, citation.end_offset
        if place is not None and start is not None and end is not None:
            spans = locate_quote(
                pages.get(place, []),
                chunk_text=chunk.text,
                start=start,
                end=end,
                page_hint=page,
                regions=place.regions,
            )
            page = spans[0].page_number if spans else page
        section = citation.source_section or section_label(chunk.section_path)
        placed.append(citation.model_copy(update={"page_number": page, "source_section": section}))
    return placed


async def load_sections(session: AsyncSession, chunk_ids: Sequence[UUID]) -> dict[UUID, str]:
    """Section labels of stored citations' chunks, for files without pages."""
    if not chunk_ids:
        return {}
    rows = await session.execute(
        select(DocumentChunk.id, DocumentChunk.section_path).where(DocumentChunk.id.in_(chunk_ids))
    )
    labels = ((chunk_id, section_label(path)) for chunk_id, path in rows.all())
    return {chunk_id: label for chunk_id, label in labels if label is not None}
