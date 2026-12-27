"""Measure citations offline: right file, right page, right passage marked.

Builds small documents with known facts (PDF text layers with wrapped and hyphenated lines,
ligatures, repeated sentences, short slides, sentences over two pages, tables, right-to-left
text; TXT and DOCX sections), runs the real extraction, cleaning, and chunking on them, builds
the citations of prepared answers, and compares page and passage with what is known. No model
or service is called, so this says nothing about whether a model cites the right chunk.

    python scripts/citation_evidence_benchmark.py
    python scripts/citation_evidence_benchmark.py --citation-service old_citation_service.py
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import random
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import fitz  # type: ignore[import-untyped]

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    from export_openapi import prepare_environment

    prepare_environment()

from app.domains.chat.services import citation_service as current_service
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.documents.extraction.extraction_service import stream_document
from app.domains.documents.extraction.models import page_to_section
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.page_render import PageRenderer, quote_boxes
from app.domains.documents.services.source_regions import locate_quote
from app.domains.documents.services.text_anchor import CONTEXT_CHARS, fold
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_extracted_sections

NAMESPACE = UUID("6f0a4f6e-54f4-4c0e-9a55-0c0f4c8a7d11")
WORDS = (
    "the team keeps a record of every change and shares it with partners after review because "
    "quality matters for daily work across regions while managers plan budgets schedules tools "
    "training suppliers reports meetings goals and services in a careful simple way"
).split()
CITIES = (
    "Berlin",
    "Madrid",
    "Lyon",
    "Oslo",
    "Porto",
    "Vienna",
    "Turin",
    "Gdansk",
    "Bergen",
    "Graz",
)
PERSIAN = (
    ("سقف هزینه سفر برای هر کارمند ۴۵۰ یورو در ماه است.", "سقف هزینه سفر ۴۵۰ یورو در ماه است."),
    ("درخواست مرخصی باید ده روز پیش از سفر ثبت شود.", "مرخصی باید ده روز پیش از سفر ثبت شود."),
)
PERSIAN_FILLER = "این بخش روش کار گروه را توضیح می‌دهد و هر سال بازبینی می‌شود. "


@dataclass
class Fact:
    kind: str
    source: str  # the sentence as it reads in the file
    answer: str
    page: int | None


@dataclass
class Document:
    name: str
    file_type: str
    pages: list[ExtractedSection]
    facts: list[Fact]
    path: Path | None = None
    chunks: list[Any] = field(default_factory=list)


def filler(rng: random.Random, sentences: int) -> str:
    parts = []
    for _ in range(sentences):
        words = [rng.choice(WORDS) for _ in range(rng.randint(8, 16))]
        parts.append(" ".join(words).capitalize() + ".")
    return " ".join(parts)


def wrap(text: str, width: int = 84, *, hyphenate: bool = False) -> str:
    lines, line = [], ""
    for word in text.split():
        if len(line) + len(word) + 1 > width:
            room = width - len(line) - 2
            if hyphenate and len(word) > 7 and room > 3 and word.isalpha():
                lines.append(f"{line} {word[:room]}-")
                line = word[room:]
                continue
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return "\n".join([*lines, line])


def write_pdf(path: Path, pages: list[str]) -> None:
    document = fitz.open()
    for text in pages:
        page = document.new_page()
        page.insert_text((60, 70), text.split("\n"), fontsize=10)
    document.save(path)
    document.close()


def write_html_pdf(path: Path, pages: list[str]) -> None:
    document = fitz.open()
    for html in pages:
        document.new_page().insert_htmlbox(fitz.Rect(50, 50, 545, 790), html)
    document.save(path)
    document.close()


def fact(index: int, kind: str, page: int | None) -> Fact:
    city, amount, days = CITIES[index % len(CITIES)], 120 + 35 * index, 5 + index
    source = (
        f"Employees of the {city} office receive a reimbursement of {amount} euros for "
        f"certified courses within {days} days after submission."
    )
    return Fact(
        kind, source, f"The {city} office reimburses {amount} euros within {days} days.", page
    )


def build_pdfs(folder: Path, rng: random.Random) -> list[Document]:
    documents = []

    def add(name: str, facts: list[Fact], pages: list[str], *, html: bool = False) -> None:
        path = folder / name
        (write_html_pdf if html else write_pdf)(path, pages)
        documents.append(Document(name, "pdf", [], facts, path))

    for hyphenate, name in ((False, "wrapped"), (True, "hyphenated")):
        facts = [fact(i, name, i + 1) for i in range(10)]
        pages = [
            wrap(f"{filler(rng, 9)} {f.source} {filler(rng, 9)}", hyphenate=hyphenate)
            for f in facts
        ]
        add(f"{name}.pdf", facts, pages)

    slides = [fact(i, "short pages", i + 1) for i in range(20)]
    add("slides.pdf", slides, [wrap(f"Slide topic {i}\n{f.source}") for i, f in enumerate(slides)])

    # The same sentence on every second page; only its neighbours tell the pages apart.
    shared = "The approval must be given by the regional manager before any payment is made."
    answer = "The regional manager must give the approval before payment is made."
    pages = [wrap(f"{filler(rng, 8)} {shared} {filler(rng, 8)}") for _ in range(8)]
    add("repeated.pdf", [Fact("repeated", shared, answer, i + 1) for i in range(8)], pages)

    texts, crossing = [""] * 9, []
    for i in range(8):
        item = fact(i, "two pages", i + 1)
        half = len(item.source) // 2
        cut = item.source.index(" ", half)
        texts[i] = f"{texts[i]} {filler(rng, 14)} {item.source[:cut]}".strip()
        texts[i + 1] = item.source[cut + 1 :]
        crossing.append(item)
    add("two_pages.pdf", crossing, [wrap(text) for text in texts])

    ligatures = []
    for i in range(6):
        source = f"The official office staff files {40 + i} certified offers before the final five."
        ligatures.append(
            Fact("ligatures", source, f"Staff files {40 + i} certified offers first.", i + 1)
        )
    html = [
        "<p style='font-size:11px'>"
        + f"{filler(rng, 7)} {f.source} {filler(rng, 7)}".replace("ffi", "\ufb03")
        .replace("ff", "\ufb00")
        .replace("fi", "\ufb01")
        + "</p>"
        for f in ligatures
    ]
    add("ligatures.pdf", ligatures, html, html=True)

    persian = [
        Fact("right to left", source, reply, i + 1) for i, (source, reply) in enumerate(PERSIAN)
    ]
    html = [
        f"<p dir='rtl' style='font-size:12px'>{PERSIAN_FILLER * 6}{f.source} {PERSIAN_FILLER * 5}</p>"
        for f in persian
    ]
    add("persian.pdf", persian, html, html=True)
    return documents


def build_texts(rng: random.Random) -> list[Document]:
    """TXT is one segment, DOCX one numbered section per paragraph: neither has pages."""
    facts = [fact(i, "txt", None) for i in range(8)]
    text = "\n\n".join(f"{filler(rng, 6)} {f.source} {filler(rng, 5)}" for f in facts)
    documents = [Document("notes.txt", "txt", [ExtractedSection(1, text, len(text))], facts)]
    facts = [fact(i, "docx", None) for i in range(8)]
    paragraphs = [part for f in facts for part in (filler(rng, 5), f.source, filler(rng, 5))]
    sections = [ExtractedSection(i + 1, p, len(p)) for i, p in enumerate(paragraphs)]
    documents.append(Document("guide.docx", "docx", sections, facts))
    return documents


async def prepare(document: Document, strategy: str) -> None:
    if document.path is not None:
        stream = stream_document(document.path, file_type="pdf")
        document.pages = [page_to_section(page) for page in stream.pages()]
        stream.close()
    document.pages, _ = clean_extracted_sections(document.pages)
    service = ChunkingService(strategy=strategy, embedding_model="text-embedding-3-small")
    document.chunks = await service.chunk(
        document_id=uuid5(NAMESPACE, document.name), pages=document.pages
    )


def overlap(left: tuple[int, int], right: tuple[int, int]) -> float:
    """Shared part of two spans over their union."""
    shared = max(0, min(left[1], right[1]) - max(left[0], right[0]))
    return shared / max(1, max(left[1], right[1]) - min(left[0], right[0]))


def places_of(document: Document, item: Fact) -> list[tuple[Any, tuple[int, int], int | None]]:
    """Every chunk passage that states the fact, with the page it is on.

    A repeated sentence is equally true on each of its pages, so any of them is right, but only
    together with the page of that very occurrence: the text before it tells which one it is.
    """
    needle = fold(item.source).text
    contexts: list[tuple[str, int | None]] = [("", item.page)]
    if item.kind == "repeated":
        contexts = []
        for page in document.pages:
            text = fold(page.text).text
            at = text.index(needle)
            contexts.append((text[max(0, at - 60) : at], page.page_number))
    places = []
    for chunk in document.chunks:
        folded = fold(chunk.text)
        for context, page_number in contexts:
            at = folded.text.find(context + needle)
            start = at + len(context)
            if at == -1:
                # A chunk can begin inside the text before the sentence.
                start = folded.text.find(needle)
                if not (0 < start < len(context) and context.endswith(folded.text[:start])):
                    start = -1
            if start != -1:
                span = folded.source_span(start, start + len(needle))
                places.append((chunk, span, page_number))
    return places


@dataclass
class Tally:
    cases: int = 0
    file: int = 0
    page: int = 0
    passage: int = 0
    pdf_cases: int = 0
    marked: int = 0
    marked_wrong: int = 0


async def run(
    service_module: Any = current_service, strategy: str = "token_recursive", *, draw: bool = True
) -> dict[str, Any]:
    legacy = service_module is not current_service
    service = service_module.CitationService()
    renderer = PageRenderer() if draw else None
    tallies: dict[str, Tally] = defaultdict(Tally)
    fallback = {"cases": 0, "right_file_count": 0}
    with tempfile.TemporaryDirectory() as folder:
        rng = random.Random(7)
        documents = [*build_pdfs(Path(folder), rng), *build_texts(rng)]
        for document in documents:
            await prepare(document, strategy)
        others = [document.chunks[0] for document in documents]
        for document in documents:
            for item in document.facts:
                places = places_of(document, item)
                if item.kind == "repeated":
                    places = [place for place in places if place[2] == item.page]
                if not places:
                    continue
                chunk = places[0][0]
                truths = [
                    (span, page)
                    for other, span, page in places_of(document, item)
                    if other is chunk
                ]
                context = service_module.CitationContextChunk(
                    document_id=chunk.document_id,
                    chunk_id=uuid5(NAMESPACE, f"{document.name}:{chunk.chunk_index}"),
                    filename=document.name,
                    page_number=chunk.page_number,
                    text=chunk.text,
                    similarity_score=0.8,
                )
                for quote in (None, item.source):
                    built = service.build_citations(
                        not_found=False,
                        answer=item.answer,
                        retrieved_chunks=[context],
                        model_citations=[
                            ParsedCitation(chunk_id=str(context.chunk_id), text_snippet=quote)
                        ],
                    ).citations[0]
                    label = "model quotes" if quote else "server finds"
                    for tally in (tallies[item.kind], tallies[f"all, {label}"], tallies["all"]):
                        await score(tally, document, item, chunk, truths, built, renderer, legacy)
                # No usable model citation: every retrieved chunk is a candidate.
                extra = [
                    service_module.CitationContextChunk(
                        document_id=other.document_id,
                        chunk_id=uuid5(NAMESPACE, f"other:{other.document_id}"),
                        filename="other",
                        page_number=other.page_number,
                        text=" ".join(other.text.split()[:60]),
                        similarity_score=0.4,
                    )
                    for other in others
                    if other.document_id != chunk.document_id
                ]
                built_all = service.build_citations(
                    not_found=False,
                    answer=item.answer,
                    retrieved_chunks=[context, *extra[:4]],
                    model_citations=[],
                ).citations
                fallback["cases"] += 1
                files = {citation.document_id for citation in built_all}
                fallback["right_file_count"] += files == {str(chunk.document_id)}
    return {"tallies": {key: vars(value) for key, value in tallies.items()}, "fallback": fallback}


async def score(
    tally: Tally,
    document: Document,
    item: Fact,
    chunk: Any,
    truths: list[tuple[tuple[int, int], int | None]],
    citation: Any,
    renderer: PageRenderer | None,
    legacy: bool,
) -> None:
    tally.cases += 1
    tally.file += citation.document_id == str(chunk.document_id)
    span = (citation.start_offset, citation.end_offset)
    marked = None not in span
    best, page = max(
        ((overlap(span, truth) if marked else 0.0, page) for truth, page in truths),
        key=lambda pair: pair[0],
    )
    tally.passage += best >= 0.5
    if best < 0.5:
        page = item.page
    if legacy:
        tally.page += citation.page_number == page
    elif document.file_type != "pdf":
        tally.page += item.page is None
    if document.path is None or legacy:
        return
    tally.pdf_cases += 1
    pages = [(page.page_number, page.text) for page in document.pages]
    spans = (
        locate_quote(
            pages,
            chunk_text=chunk.text,
            start=span[0],
            end=span[1],
            page_hint=chunk.page_number,
        )
        if marked
        else []
    )
    tally.page += (spans[0].page_number if spans else chunk.page_number) == page
    if not spans or renderer is None:
        return
    text = dict(pages)[spans[0].page_number]
    part = spans[0]
    [drawn] = await renderer.render(document.path, [part.page_number])
    boxes = quote_boxes(
        drawn.words,
        text[part.start : part.end],
        before=text[max(0, part.start - CONTEXT_CHARS) : part.start],
        after=text[part.end : part.end + CONTEXT_CHARS],
    )
    inside = "".join(
        word.text
        for word in drawn.words
        if any(
            box[0] <= (word.box[0] + word.box[2]) / 2 <= box[2]
            and box[1] <= (word.box[1] + word.box[3]) / 2 <= box[3]
            for box in boxes
        )
    )
    marked_text, wanted = fold(inside).text, fold(item.source).text
    right = bool(marked_text) and (
        (wanted in marked_text or marked_text in wanted)
        and part.page_number == page
        and len(marked_text) >= len(wanted) / 4
    )
    tally.marked += right
    tally.marked_wrong += bool(boxes) and not right


def load_service(path: Path) -> Any:
    spec = importlib.util.spec_from_file_location("compared_citation_service", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--citation-service", type=Path, help="another citation_service.py")
    parser.add_argument("--strategy", default="token_recursive")
    options = parser.parse_args()
    module = load_service(options.citation_service) if options.citation_service else current_service
    print(json.dumps(asyncio.run(run(module, options.strategy)), indent=1))


if __name__ == "__main__":
    main()
