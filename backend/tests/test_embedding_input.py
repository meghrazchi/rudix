"""The embedded text of a chunk: title and heading path, then the chunk text."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.config import settings
from app.domains.documents.chunking.hashing import compute_chunk_hash
from app.domains.documents.services.embedding_input import (
    context_header,
    embedding_input_hash,
    embedding_inputs,
    embedding_text,
)


def _chunk(path: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(), text="The notice period is 30 days.", token_count=8, section_path=path
    )


@pytest.mark.parametrize(
    ("filename", "path", "expected"),
    [
        ("leave-policy_2026.pdf", "Leave > Notice", "leave policy 2026 > Leave > Notice"),
        ("leave.pdf", "page:3", "leave"),
        ("leave.pdf", "page:3:table:1", "leave"),
        ("leave.pdf", None, "leave"),
        ("leave policy.pdf", "Leave Policy > Notice", "Leave Policy > Notice"),
        ("", "", ""),
    ],
)
def test_context_header(filename: str, path: str | None, expected: str) -> None:
    assert context_header(path, filename=filename) == expected


def test_header_is_embedded_and_counted_but_not_stored() -> None:
    chunk = _chunk("Notice")
    (item,) = embedding_inputs([chunk], filename="contract.pdf")
    assert item.text == "contract > Notice\n\nThe notice period is 30 days."
    assert item.token_count > chunk.token_count
    assert chunk.text == "The notice period is 30 days."


def test_hash_without_header_equals_the_text_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    chunk = _chunk("Notice")
    assert embedding_input_hash(chunk, filename="a.pdf") != compute_chunk_hash(chunk.text)
    monkeypatch.setattr(settings, "embedding_context_header_enabled", False)
    assert embedding_text(chunk, filename="a.pdf") == chunk.text
    assert embedding_input_hash(chunk, filename="a.pdf") == compute_chunk_hash(chunk.text)
