"""Near-duplicate collapse of retrieved chunks by ``chunk_hash`` (1.2.0, R12-10).

Chunks whose text hashes equal (the same passage in several documents, versions, or
re-uploads) carry the same evidence; only the best-scored one is kept so the prompt does not
pay for it repeatedly. The kept chunk is the first of the input order among equals with the
highest similarity, and the input order of the survivors is preserved. A chunk without a
known hash is always kept.

``drop_repeated_text`` removes, within one document, a chunk whose whole text is part of
another selected chunk. Only white space may differ, so a passage that differs
in one value is never dropped, and the same passage in another document keeps its citation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from app.domains.chat.services.retrieved_chunk import RetrievedChunk


@dataclass(frozen=True)
class CollapseResult:
    chunks: list[RetrievedChunk]
    collapsed_count: int


def collapse_near_duplicates(
    chunks: list[RetrievedChunk], hashes: Mapping[UUID, str | None]
) -> CollapseResult:
    best: dict[str, RetrievedChunk] = {}
    for chunk in chunks:
        digest = hashes.get(chunk.chunk_id)
        if digest is None:
            continue
        current = best.get(digest)
        if current is None or chunk.similarity_score > current.similarity_score:
            best[digest] = chunk
    kept: list[RetrievedChunk] = []
    for chunk in chunks:
        digest = hashes.get(chunk.chunk_id)
        if digest is None or best[digest] is chunk:
            kept.append(chunk)
    return CollapseResult(chunks=kept, collapsed_count=len(chunks) - len(kept))


def drop_repeated_text(chunks: list[RetrievedChunk]) -> CollapseResult:
    """``chunks`` without those repeated inside another chunk of the same document."""
    plain = [f" {' '.join(chunk.text.split())} " for chunk in chunks]

    def repeated(at: int) -> bool:
        return any(
            other != at
            and chunks[other].document_id == chunks[at].document_id
            and plain[at] in plain[other]
            # Of two equal texts the better ranked one stays.
            and (len(plain[other]) > len(plain[at]) or other < at)
            for other in range(len(chunks))
        )

    kept = [chunk for at, chunk in enumerate(chunks) if not repeated(at)]
    return CollapseResult(chunks=kept, collapsed_count=len(chunks) - len(kept))
