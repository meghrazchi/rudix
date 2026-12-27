"""The text that is embedded for a chunk: a short context header and the chunk text.

A chunk such as "The notice period is 30 days" does not say which contract or section it
belongs to. The header (document name and heading path) is part of the embedded text only:
the stored chunk, the prompt, and citations keep the original text, so the header costs a few
embedding tokens once and nothing per answer.

``embedding_input_hash`` identifies the embedded text for vector reuse. Without a header it
equals ``compute_chunk_hash`` of the chunk text, so vectors written before stay reusable for
exactly the chunks whose embedded text is still the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.domains.documents.chunking.hashing import compute_chunk_hash

_MAX_TITLE_CHARS = 120
_MAX_PATH_CHARS = 200
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,5}$")
_SEPARATORS = re.compile(r"[\s_\-]+")
# Locators written for chunks without headings ("page:3", "page:3:table:1") carry no meaning.
_LOCATOR = re.compile(r"^page:\d+(:table:\d+)?$")
# Arabic and Persian text has about two characters per token, the other languages more.
_HEADER_CHARS_PER_TOKEN = 2


@dataclass(frozen=True)
class EmbeddingInput:
    """What ``EmbeddingService.embed_chunks`` reads of a chunk."""

    id: UUID
    text: str
    token_count: int


def document_title(filename: str) -> str:
    """A readable title from a file name: ``leave-policy_2026.pdf`` is ``leave policy 2026``."""
    stem = _EXTENSION.sub("", filename.strip())
    return _SEPARATORS.sub(" ", stem).strip()[:_MAX_TITLE_CHARS]


def heading_path(section_path: str | None) -> str:
    """The heading path of a chunk, or an empty string for a page locator."""
    path = (section_path or "").strip()
    return "" if _LOCATOR.match(path) else path[:_MAX_PATH_CHARS]


def context_header(section_path: str | None, *, filename: str) -> str:
    if not settings.embedding_context_header_enabled:
        return ""
    title = document_title(filename)
    path = heading_path(section_path)
    if path.split(" > ")[0].casefold() == title.casefold():
        return path
    return " > ".join(part for part in (title, path) if part)


def embedding_text(chunk: Any, *, filename: str) -> str:
    header = context_header(getattr(chunk, "section_path", None), filename=filename)
    text = str(chunk.text)
    return f"{header}\n\n{text}" if header else text


def embedding_input_hash(chunk: Any, *, filename: str) -> str:
    return compute_chunk_hash(embedding_text(chunk, filename=filename))


def embedding_inputs(chunks: list[Any], *, filename: str) -> list[EmbeddingInput]:
    """The rows as embedding inputs; the token count includes a safe bound of the header."""
    inputs = []
    for chunk in chunks:
        text = embedding_text(chunk, filename=filename)
        added = len(text) - len(chunk.text)
        inputs.append(
            EmbeddingInput(chunk.id, text, chunk.token_count + added // _HEADER_CHARS_PER_TOKEN)
        )
    return inputs
