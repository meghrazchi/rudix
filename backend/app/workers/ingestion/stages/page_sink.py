"""Writes extracted pages as they come; holds back the pages that OCR may change."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from app.core.config import settings
from app.domains.documents.extraction.models import PageExtractionResult
from app.domains.documents.extraction.page_content import (
    PageContent,
    native_content,
    ocr_content,
    picture_content,
    with_repeated_header,
)
from app.domains.documents.extraction.pdf_tables import ContinuedTables
from app.domains.documents.ocr.need import OcrNeed, ocr_need
from app.domains.documents.services.ocr_service import (
    PYMUPDF,
    choose_recognizer,
    merge_ocr_with_sections,
)
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import expand_presentation_forms
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.engines import Fingerprint, SequenceHasher
from app.workers.ingestion.pages import PageWriter, page_record, table_to_dict
from app.workers.ingestion.stages.base import StageName


@dataclass(frozen=True)
class _Deferred:
    slot: int
    section: ExtractedSection
    extras: dict[str, Any]
    page: PageExtractionResult | None
    need: OcrNeed


class PageSink:
    """``add`` every extracted page, then ``write_deferred`` with the OCR results."""

    def __init__(self, ctx: StageContext, *, defer_ocr_candidates: bool) -> None:
        self.writer = PageWriter(ctx, StageName.extract)
        self.defer = defer_ocr_candidates
        self.min_chars = settings.ocr_min_text_chars_per_page
        self.pictures = (
            defer_ocr_candidates
            and settings.ocr_read_pictures
            and choose_recognizer(settings.ocr_recognizer) != PYMUPDF
        )
        self.page_count = 0
        # Page number and char count only (no text), for OCR detection.
        self.stats: list[ExtractedSection] = []
        self.deferred: list[_Deferred] = []
        self.ocr_tables = 0
        self._continued = ContinuedTables()
        # R15-03: counts and hashes of the extracted pages (before OCR), never text.
        self.chars = 0
        self.tables = 0
        self.page_numbers = SequenceHasher()
        self.texts = SequenceHasher()

    @property
    def picture_pages(self) -> list[int]:
        return [d.section.page_number for d in self.deferred if d.need == OcrNeed.pictures]

    def fingerprint(self) -> Fingerprint:
        return Fingerprint(
            counts={"pages": self.page_count, "chars": self.chars, "tables": self.tables},
            hashes={
                "page_numbers": self.page_numbers.hexdigest(),
                "text": self.texts.hexdigest(),
            },
        )

    async def add(
        self,
        section: ExtractedSection,
        extras: dict[str, Any],
        page: PageExtractionResult | None = None,
    ) -> None:
        """``page`` carries the boxes; without it (legacy path) only the text is written."""
        self.page_count += 1
        self.chars += section.char_count
        self.tables += len(extras.get("tables", ()))
        self.page_numbers.update(section.page_number)
        self.texts.update(section.text)
        need = self._need(section, page) if self.defer else OcrNeed.none
        if self.defer:
            enough = max(section.char_count, self.min_chars)
            count = min(section.char_count, self.min_chars - 1) if need == OcrNeed.full else enough
            self.stats.append(ExtractedSection(section.page_number, "", count))
        if need == OcrNeed.none:
            content = native_content(page) if page is not None else None
            await self.writer.add(self._record(section, extras, content))
            return
        self.deferred.append(_Deferred(self.writer.reserve(), section, extras, page, need))

    def _need(self, section: ExtractedSection, page: PageExtractionResult | None) -> OcrNeed:
        if page is None:
            return OcrNeed.full if section.char_count < self.min_chars else OcrNeed.none
        return ocr_need(page, min_chars=self.min_chars, pictures=self.pictures)

    def _record(
        self, section: ExtractedSection, extras: dict[str, Any], content: PageContent | None
    ) -> dict[str, Any]:
        if content is None:
            return _plain_letters(section, extras)
        number = section.page_number
        tables = self._continued.add(number, content.tables)
        for before, table in zip(content.tables, tables, strict=True):
            if table is not before:
                with_repeated_header(content, before, table)
        values: dict[str, Any] = {}
        if content.blocks is not None:
            values["blocks"] = content.blocks
        if tables:
            values["tables"] = [table_to_dict(table) for table in tables]
            values["table_context"] = content.table_context
        return _plain_letters(ExtractedSection(number, content.text, len(content.text)), values)

    async def write_deferred(self, ocr_result: Any | None, pictures: Any | None = None) -> None:
        """Pages without a result keep their text layer."""
        self._continued = ContinuedTables()
        recognized = {p.page_number: p for p in ocr_result.pages} if ocr_result else {}
        seen = {p.page_number: p for p in pictures.pages} if pictures else {}
        for item in self.deferred:
            section, page = item.section, item.page
            result = recognized.get(section.page_number)
            content: PageContent | None = None
            if page is None:
                if ocr_result is not None:
                    section = merge_ocr_with_sections(
                        [section], ocr_result, min_chars_per_page=self.min_chars
                    )[0]
            elif item.need == OcrNeed.full:
                content = (
                    ocr_content(page, result, min_chars=self.min_chars)
                    if result is not None
                    else native_content(page)
                )
            else:
                content = picture_content(page, seen.get(section.page_number))
            if content is not None:
                self.ocr_tables += content.ocr_tables
            record = self._record(section, item.extras, content)
            await self.writer.add(record, slot=item.slot)
        self.deferred.clear()
        await self.writer.flush()


def _plain_letters(section: ExtractedSection, extras: dict[str, Any]) -> dict[str, Any]:
    """The page record with ``expand_presentation_forms`` applied to every text, boxes and
    tables included, so that the blocks still match the page text."""
    text = expand_presentation_forms(section.text)
    count = section.char_count + len(text) - len(section.text)
    return page_record(replace(section, text=text, char_count=count), **_expanded(extras))


def _expanded(value: Any) -> Any:
    if isinstance(value, str):
        return expand_presentation_forms(value)
    if isinstance(value, dict):
        return {key: _expanded(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_expanded(item) for item in value]
    return value
