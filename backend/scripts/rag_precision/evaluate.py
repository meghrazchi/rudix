"""Metrics of one chunking and retrieval configuration over the generated corpus."""

from __future__ import annotations

import re
import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid5

from app.domains.chat.services.hybrid_retrieval_service import merge_with_rrf
from app.domains.chat.services.keyword_retrieval_service import KeywordRetrievedCandidate
from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
from app.domains.documents.chunking.strategies._base import resolve_encoding
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.embedding_input import embedding_text
from app.domains.documents.services.table_chunking_service import build_docx_table_chunk
from scripts.rag_precision.corpus import Doc
from scripts.rag_precision.search import Embedder, KeywordIndex

_IGNORED = re.compile(r"[\s\-\u00ad\u2010]+")
_SHINGLE = 8


@dataclass(frozen=True)
class Config:
    name: str
    strategy: str
    size: int
    overlap: int
    # Title and heading path in the embedded text.
    header: bool = False
    # vector | hybrid (every word must match) | hybrid_relaxed (then any word)
    search: str = "vector"
    top_k: int = 5
    # The separate table chunk of the pipeline as one piece (the behaviour before).
    whole_table_chunk: bool = False


@dataclass
class Indexed:
    doc: Doc
    id: Any
    text: str
    tokens: int
    page_number: int | None
    section_path: str | None
    chunk_type: str = "text"


@dataclass
class Scores:
    config: Config
    chunks: int
    whole: float
    recall: dict[str, float]
    mrr: float
    context_tokens: float
    duplicate_share: float
    size_p5: float
    size_p50: float
    size_p95: float
    size_max: int
    broken: float
    # Share of answered questions whose chunk names the page the answer starts on.
    page: float
    seconds: float
    by_kind: dict[str, float] = field(default_factory=dict)


def compact(text: str) -> str:
    return _IGNORED.sub("", text.replace("\ufb01", "fi")).casefold()


def _table_rows(doc: Doc) -> list[list[str]]:
    lines = [ln for page in doc.pages for ln in page.text.split("\n") if ln.startswith("|")]
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return [row for row in rows if set("".join(row)) != {"-"}]


async def index_corpus(config: Config, docs: Sequence[Doc]) -> list[Indexed]:
    service = ChunkingService(
        strategy=config.strategy,
        chunk_size_tokens=config.size,
        chunk_overlap_tokens=config.overlap,
        embedding_model="text-embedding-3-small",
    )
    encoding = resolve_encoding("text-embedding-3-small")
    found: list[Indexed] = []
    for doc in docs:
        context = {"file_type": doc.file_type, "ocr_applied": doc.ocr}
        chunks = await service.chunk(document_id=doc.id, pages=doc.pages, document_context=context)
        found += [
            Indexed(
                doc,
                uuid5(doc.id, str(chunk.chunk_index)),
                chunk.text,
                chunk.token_count,
                chunk.page_number,
                chunk.section_path,
            )
            for chunk in chunks
        ]
        if config.whole_table_chunk and doc.kind == "table":
            table = build_docx_table_chunk(_table_rows(doc), table_index=0, page_number=1)
            tokens = len(encoding.encode(table.text))
            found.append(Indexed(doc, uuid5(doc.id, "table"), table.text, tokens, 1, None, "table"))
    return found


def _broken_edges(text: str, source_words: frozenset[str]) -> bool:
    """The chunk starts or ends inside a word or number, or holds a broken character."""
    parts = text.split()
    return "\ufffd" in text or parts[0] not in source_words or parts[-1] not in source_words


def _duplicate_share(texts: list[str]) -> float:
    """Share of eight-word sequences in the context that an earlier chunk already has."""
    seen: set[tuple[str, ...]] = set()
    repeated = total = 0
    for text in texts:
        parts = text.split()
        own = {tuple(parts[i : i + _SHINGLE]) for i in range(len(parts) - _SHINGLE + 1)}
        repeated += len(own & seen)
        total += len(own)
        seen |= own
    return repeated / total if total else 0.0


def _answer_page(doc: Doc, answer: str) -> int:
    """The page the answer starts on (it may go on after the page break)."""
    start = answer[:24]
    return next((page.page_number for page in doc.pages if start in compact(page.text)), 0)


def _merge(vector: list[int], keyword: list[int], items: list[Indexed]) -> list[int]:
    where = {item.id: index for index, item in enumerate(items)}

    def common(index: int) -> dict[str, Any]:
        item = items[index]
        return {
            "document_id": item.doc.id,
            "chunk_id": item.id,
            "filename": item.doc.filename,
            "page_number": item.page_number,
            "text": item.text,
            "section_path": item.section_path,
        }

    merged = merge_with_rrf(
        vector_candidates=[
            RetrievedCandidate(**common(i), similarity_score=1 - rank / 100)
            for rank, i in enumerate(vector)
        ],
        keyword_candidates=[
            KeywordRetrievedCandidate(**common(i), keyword_score=1.0, exact_match_hit=False)
            for i in keyword
        ],
        vector_weight=0.7,
        rrf_k=60,
        exact_match_boost=1.5,
        exact_match_tokens=[],
    )
    return [where[candidate.chunk_id] for candidate in merged]


async def evaluate(config: Config, docs: Sequence[Doc], embed: Embedder) -> Scores:
    started = time.perf_counter()
    items = await index_corpus(config, docs)
    seconds = time.perf_counter() - started
    inputs = [
        embedding_text(item, filename=item.doc.filename) if config.header else item.text
        for item in items
    ]
    vectors = embed(inputs, "passage")
    # The full-text columns index the chunk text without the header.
    keywords = KeywordIndex([item.text for item in items])
    compacted = [compact(item.text) for item in items]
    questions = [(doc, question) for doc in docs for question in doc.questions]
    queries = embed([question.text for _doc, question in questions], "query")
    whole = mrr = 0.0
    pages: list[bool] = []
    hits = {1: 0, 3: 0, config.top_k: 0}
    context: list[int] = []
    duplicates: list[float] = []
    kinds: dict[str, list[int]] = {}
    for (doc, question), query in zip(questions, queries, strict=True):
        wanted = [compact(part) for part in question.answer]
        good = {
            index
            for index, item in enumerate(items)
            if item.doc is doc and all(part in compacted[index] for part in wanted)
        }
        whole += bool(good)
        pages += [items[index].page_number == _answer_page(doc, wanted[0]) for index in good]
        ranked = [int(i) for i in (-(vectors @ query)).argsort(kind="stable")[:20]]
        if config.search != "vector":
            relaxed = config.search == "hybrid_relaxed"
            ranked = _merge(ranked, keywords.rank(question.text, 20, relaxed=relaxed), items)
        rank = next((at for at, index in enumerate(ranked, start=1) if index in good), None)
        for limit in hits:
            hits[limit] += rank is not None and rank <= limit
        mrr += 1 / rank if rank is not None and rank <= 10 else 0.0
        kinds.setdefault(f"{doc.kind}-{doc.language}", []).append(
            int(rank is not None and rank <= config.top_k)
        )
        sent = ranked[: config.top_k]
        context.append(sum(items[index].tokens for index in sent))
        duplicates.append(_duplicate_share([items[index].text for index in sent]))
    count = len(questions)
    sizes = sorted(item.tokens for item in items)
    source_words = {
        doc.filename: frozenset(word for page in doc.pages for word in page.text.split())
        for doc in docs
    }
    edges = [
        _broken_edges(item.text, source_words[item.doc.filename])
        for item in items
        if not item.doc.ocr and item.chunk_type == "text"
    ]
    cuts = statistics.quantiles(sizes, n=20)
    return Scores(
        config=config,
        chunks=len(items),
        whole=whole / count,
        recall={f"@{limit}": hit / count for limit, hit in hits.items()},
        mrr=mrr / count,
        context_tokens=statistics.mean(context),
        duplicate_share=statistics.mean(duplicates),
        size_p5=cuts[0],
        size_p50=statistics.median(sizes),
        size_p95=cuts[-1],
        size_max=sizes[-1],
        broken=sum(edges) / len(edges),
        page=sum(pages) / len(pages),
        seconds=seconds,
        by_kind={kind: sum(found) / len(found) for kind, found in sorted(kinds.items())},
    )
