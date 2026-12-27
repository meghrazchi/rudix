"""Structure-aware chunking: whole sentences, clauses, list items, and table rows.

- A heading starts a chunk; short sections of one page are kept together.
- Blocks are packed whole up to ``chunk_size_tokens``. A longer paragraph is cut between
  sentences, a longer sentence between words, never inside a word or number.
- A chunk that continues a section starts with its heading, a list with its lead-in line, a
  table with its header row, so every chunk can be read on its own.
- Overlap is used only where a cut separates text that belongs together: inside a paragraph
  (the last sentence) and between chat messages (the last message).
- Real pages (PDF) are a boundary unless a paragraph or table continues on the next page.
- ``source_regions`` keeps the page, character range, and boxes of the source blocks.

The result depends on the pages and the profile only, so indexing again gives the same chunks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Any
from uuid import UUID

from app.domains.documents.chunking.config import ChunkingProfileConfig
from app.domains.documents.chunking.protocol import ChunkPayload, PageLike
from app.domains.documents.chunking.sentences import split_sentences
from app.domains.documents.chunking.source_map import (
    PageBoxes,
    Span,
    source_regions,
    split_span,
)
from app.domains.documents.chunking.strategies._base import encode_text, resolve_encoding
from app.domains.documents.chunking.strategies.blocks import SectionTracker
from app.domains.documents.chunking.structure import (
    CODE,
    HEADING,
    ITEM,
    MESSAGE,
    PARAGRAPH,
    TABLE,
    StructBlock,
    StructureParser,
)
from app.domains.documents.chunking.text_repair import continue_text

STRATEGY_NAME = "structured"
STRATEGY_VERSION = "1.0"

# File types whose "pages" are paragraphs or text segments, not pages with a layout.
_FLOW_FILE_TYPES = frozenset({"docx", "txt", "md"})
_LEAD_IN_MAX_TOKENS = 40
_SECTION_PATH_MAX_CHARS = 512
_LINE_KINDS = frozenset({ITEM, TABLE, MESSAGE, CODE})


@dataclass
class _Piece:
    kind: str
    text: str
    tokens: int
    # None for repeated text (heading, lead-in, table header, overlap).
    span: Span | None
    # Starts a new sentence of the paragraph the previous piece belongs to.
    inline: bool = False


@dataclass
class _Buffer:
    pieces: list[_Piece] = field(default_factory=list)
    tokens: int = 0
    paths: list[str] = field(default_factory=list)

    @property
    def has_content(self) -> bool:
        return any(piece.kind != HEADING and piece.span is not None for piece in self.pieces)

    def add(self, piece: _Piece, path: str) -> None:
        self.pieces.append(piece)
        # One more for the separator between two pieces.
        self.tokens += piece.tokens + 1
        if piece.span is not None:
            self.paths.append(path)


class StructuredStrategy:
    name: str = STRATEGY_NAME
    version: str = STRATEGY_VERSION
    supported_file_types: frozenset[str] | None = None
    supported_languages: frozenset[str] | None = None

    def __init__(
        self,
        *,
        chunk_size_tokens: int,
        chunk_overlap_tokens: int,
        embedding_model: str,
        index_version: str,
        file_type: str = "pdf",
    ) -> None:
        if chunk_overlap_tokens >= chunk_size_tokens:
            raise ValueError("chunk_overlap_tokens must be smaller than chunk_size_tokens")
        self.chunk_size_tokens = chunk_size_tokens
        self.chunk_overlap_tokens = chunk_overlap_tokens
        self.embedding_model = embedding_model.strip()
        self.index_version = index_version.strip()
        self._paged = file_type.lower() not in _FLOW_FILE_TYPES
        self._encoding = resolve_encoding(self.embedding_model)
        # A section shorter than this shares its chunk with the next one of the same page.
        self._short_section = max(1, chunk_size_tokens // 4)

    @classmethod
    def from_profile(
        cls, profile: ChunkingProfileConfig, embedding_model: str, index_version: str
    ) -> StructuredStrategy:
        return cls(
            chunk_size_tokens=profile.chunk_size_tokens,
            chunk_overlap_tokens=profile.chunk_overlap_tokens,
            embedding_model=embedding_model,
            index_version=index_version,
            file_type=str(profile.strategy_options.get("file_type", "pdf")),
        )

    async def chunk(self, *, document_id: UUID, pages: Sequence[PageLike]) -> list[ChunkPayload]:
        blocks = StructureParser(pages, paged=self._paged).parse()
        self._sources = {page.page_number: page.text for page in pages}
        self._boxes = {
            page.page_number: PageBoxes(page.text, page_blocks)
            for page in pages
            if (page_blocks := getattr(page, "blocks", None))
        }
        self._document_id = document_id
        self._result: list[ChunkPayload] = []
        self._tracker = SectionTracker()
        self._heading: _Piece | None = None
        self._lead_in: _Piece | None = None
        self._buffer = _Buffer()
        for block in blocks:
            self._add_block(block)
        self._flush()
        return self._result

    def _count(self, text: str) -> int:
        return len(encode_text(self._encoding, text))

    def _piece(self, kind: str, text: str, span: Span | None, *, inline: bool = False) -> _Piece:
        return _Piece(kind, text, self._count(text), span, inline)

    # -- blocks ------------------------------------------------------------------------------

    def _add_block(self, block: StructBlock) -> None:
        self._break_page(block)
        if block.kind == HEADING:
            self._add_heading(block)
            return
        inline = block.continued and block.kind in (PARAGRAPH, ITEM)
        piece = self._piece(block.kind, block.text, block.span, inline=inline)
        if block.kind not in _LINE_KINDS:
            self._lead_in = None
        if block.kind == TABLE:
            self._add_rows(block, piece)
        elif self._fits(piece):
            self._put(piece)
        elif piece.tokens + self._opening_tokens(block.kind) <= self.chunk_size_tokens:
            self._continue_section(block.kind, self._overlap_before(block), piece.tokens)
            self._put(piece)
        else:
            self._add_split(block)
        if block.kind == PARAGRAPH and block.text.endswith(":"):
            short = piece.tokens <= _LEAD_IN_MAX_TOKENS
            self._lead_in = _Piece(PARAGRAPH, piece.text, piece.tokens, None) if short else None

    def _break_page(self, block: StructBlock) -> None:
        last = next((p for p in reversed(self._buffer.pieces) if p.span is not None), None)
        if not self._paged or last is None or last.span is None or block.continued:
            return
        if last.span.page_number != block.span.page_number and self._buffer.has_content:
            if block.kind == HEADING:
                self._flush()
            else:
                self._continue_section(block.kind)

    def _add_heading(self, block: StructBlock) -> None:
        if self._buffer.has_content and self._buffer.tokens >= self._short_section:
            self._flush()
        self._tracker.update(block.level, block.text)
        piece = self._piece(HEADING, block.text, block.span)
        self._heading = _Piece(HEADING, piece.text, piece.tokens, None)
        self._lead_in = None
        if not self._fits(piece):
            self._flush()
        self._put(piece)

    def _add_rows(self, block: StructBlock, whole: _Piece) -> None:
        """A table row by row; every chunk of it starts with the header rows."""
        if self._fits(whole):
            self._put(whole)
            return
        rows = block.text.split("\n")
        spans = _row_spans(block.span, self._sources[block.span.page_number])
        header = "\n".join(rows[: block.header_rows])
        header_piece = self._piece(TABLE, header, None)
        if header_piece.tokens > self.chunk_size_tokens // 2:
            header_piece = _Piece(TABLE, "", 0, None)
        for number, (row, span) in enumerate(zip(rows, spans, strict=True)):
            piece = self._piece(TABLE, row, span)
            if not self._fits(piece):
                self._continue_section(TABLE)
                if number >= block.header_rows and header_piece.text:
                    self._put(header_piece)
            if self._fits(piece):
                self._put(piece)
            else:
                self._add_words(piece)

    def _add_split(self, block: StructBlock) -> None:
        """A block longer than one chunk, sentence by sentence with one sentence overlap."""
        lines = block.kind == CODE
        parts = block.text.split("\n") if lines else split_sentences(block.text)
        spans = split_span(block.span, self._sources[block.span.page_number], parts)
        previous: _Piece | None = None
        for part, span in zip(parts, spans, strict=True):
            piece = self._piece(block.kind, part, span, inline=previous is not None and not lines)
            if not self._fits(piece):
                overlap = None if lines else previous
                self._continue_section(block.kind, overlap, piece.tokens)
            if self._fits(piece):
                self._put(piece)
            else:
                self._add_words(piece)
            previous = piece

    def _add_words(self, piece: _Piece) -> None:
        """A sentence or row longer than one chunk, cut between words."""
        assert piece.span is not None
        room = self.chunk_size_tokens - self._opening_tokens(piece.kind) - 1
        parts = _pack_words(piece.text, room, self._count)
        source = self._sources[piece.span.page_number]
        for part, span in zip(parts, split_span(piece.span, source, parts), strict=True):
            cut = self._piece(piece.kind, part, span)
            if not self._fits(cut):
                if self._buffer.has_content:
                    self._continue_section(piece.kind)
                else:
                    self._flush()
            self._put(cut)

    # -- the current chunk -------------------------------------------------------------------

    def _fits(self, piece: _Piece) -> bool:
        return self._buffer.tokens + piece.tokens <= self.chunk_size_tokens

    def _put(self, piece: _Piece) -> None:
        self._buffer.add(piece, self._tracker.path)

    def _overlap_before(self, block: StructBlock) -> _Piece | None:
        """The text a block belongs to when a cut comes before it: the last message of a
        thread, or the last sentence of the paragraph the block continues."""
        last = self._buffer.pieces[-1]
        assert last.span is not None
        if block.kind == last.kind == MESSAGE:
            return last
        if not block.continued:
            return None
        parts = split_sentences(last.text)
        span = split_span(last.span, self._sources[last.span.page_number], parts)[-1]
        return self._piece(last.kind, parts[-1], span)

    def _opening(self, kind: str) -> list[_Piece]:
        """What a chunk that continues a section starts with, a quarter of it at most."""
        lead_in = self._lead_in if kind in _LINE_KINDS else None
        opening: list[_Piece] = []
        left = self.chunk_size_tokens // 4
        for piece in (self._heading, lead_in):
            if piece is not None and piece.tokens < left:
                opening.append(piece)
                left -= piece.tokens + 1
        return opening

    def _opening_tokens(self, kind: str) -> int:
        return sum(piece.tokens + 1 for piece in self._opening(kind))

    def _continue_section(
        self, kind: str, overlap: _Piece | None = None, incoming: int = 0
    ) -> None:
        """Close the chunk and open the next one inside the same section. ``overlap`` is
        repeated when it is short enough and leaves room for the ``incoming`` tokens."""
        if not self._buffer.has_content:
            return
        self._flush()
        for piece in self._opening(kind):
            self._put(piece)
        if overlap is not None and overlap.tokens <= self.chunk_overlap_tokens:
            if self._buffer.tokens + overlap.tokens + 1 + incoming <= self.chunk_size_tokens:
                self._put(replace(overlap, inline=False))

    def _flush(self) -> None:
        buffer, self._buffer = self._buffer, _Buffer()
        spans = [piece.span for piece in buffer.pieces if piece.span is not None]
        if not spans:
            return
        text = _join(buffer.pieces)
        weights: dict[int, int] = {}
        for piece in buffer.pieces:
            if piece.span is not None:
                page = piece.span.page_number
                weights[page] = weights.get(page, 0) + piece.tokens
        self._result.append(
            ChunkPayload(
                document_id=self._document_id,
                page_number=max(weights, key=lambda page: (weights[page], -page)),
                chunk_index=len(self._result),
                text=text,
                token_count=self._count(text),
                embedding_model=self.embedding_model,
                index_version=self.index_version,
                strategy_name=STRATEGY_NAME,
                strategy_version=STRATEGY_VERSION,
                section_path=_common_path(buffer.paths),
                block_type=_main_kind(buffer.pieces),
                source_regions=source_regions(spans, self._boxes),
            )
        )


def _row_spans(span: Span, source: str) -> list[Span]:
    """The range of every line of a table; its block has one line per row."""
    spans = []
    start = span.start
    for line in source[span.start : span.end].split("\n"):
        spans.append(Span(span.page_number, start, start + len(line)))
        start += len(line) + 1
    return spans


def _pack_words(text: str, limit: int, count: Any) -> list[str]:
    parts: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if count(candidate) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
        # One word over the limit (encoded data): halves until each part fits.
        pending = [word]
        while pending and count(pending[0]) > limit and len(pending[0]) > 1:
            head = pending.pop(0)
            pending[:0] = [head[: len(head) // 2], head[len(head) // 2 :]]
            while len(pending) > 1 and count(pending[0]) <= limit:
                parts.append(pending.pop(0))
        current = pending[0] if pending else ""
    return [*parts, current] if current else parts


def _join(pieces: Sequence[_Piece]) -> str:
    text = pieces[0].text
    for before, piece in pairwise(pieces):
        if piece.inline and before.kind != HEADING:
            text = continue_text(text, piece.text)
            continue
        if before.kind == HEADING or (before.kind == piece.kind and piece.kind in _LINE_KINDS):
            separator = "\n"
        else:
            separator = "\n\n"
        text = f"{text}{separator}{piece.text}"
    return text


def _common_path(paths: Sequence[str]) -> str | None:
    """The heading path all parts of the chunk share, or the first one's."""
    unique = list(dict.fromkeys(path for path in paths if path))
    if not unique:
        return None
    levels = [path.split(" > ") for path in unique]
    shared = []
    for names in zip(*levels, strict=False):
        if len(set(names)) > 1:
            break
        shared.append(names[0])
    return (" > ".join(shared) or unique[0])[:_SECTION_PATH_MAX_CHARS]


def _main_kind(pieces: Sequence[_Piece]) -> str:
    """The block type with the most tokens (messages count as paragraphs)."""
    weights: dict[str, int] = {}
    for piece in pieces:
        kind = PARAGRAPH if piece.kind == MESSAGE else piece.kind
        weights[kind] = weights.get(kind, 0) + (piece.tokens if kind != HEADING else 0)
    return max(weights, key=lambda kind: weights[kind])
