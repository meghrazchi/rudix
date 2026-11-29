"""Scope inventory: question detection, snippets, admin short-circuits, answer text."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat import scope_inventory as si
from app.models.document import Document


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("", False),
        ("   ", False),
        ("What is the refund policy?", False),
        ("Which files are included?", True),
        ("list all documents please", True),
        ("Show sources", True),
        ("list the file", False),
        ("tell me about the files", True),
        ("Summarise this document", False),
    ],
)
def test_is_scope_inventory_question(question: str, expected: bool) -> None:
    assert si._is_scope_inventory_question(question) is expected


def test_snippet_collapses_whitespace_and_truncates_on_word_boundary() -> None:
    assert si._scope_inventory_snippet("a   b \n c") == "a b c"
    long = " ".join(["word"] * 400)
    snippet = si._scope_inventory_snippet(long)
    assert len(snippet) <= si._SCOPE_INVENTORY_SNIPPET_CHARS
    assert snippet.endswith("word") and not snippet.endswith(" ")


def _principal() -> Any:
    return SimpleNamespace()


async def test_admin_document_id_filter_returns_ids_untouched(db_session: AsyncSession) -> None:
    ids = [uuid4(), uuid4()]
    org = uuid4()
    for roles in (["owner"], ["admin", "member"]):
        out = await si._filter_authorized_document_ids_for_chat(
            db_session,
            principal=_principal(),
            organization_id=org,
            user_id=uuid4(),
            user_roles=roles,
            document_ids=ids,
        )
        assert out == ids
    for passthrough in (None, []):
        out = await si._filter_authorized_document_ids_for_chat(
            db_session,
            principal=_principal(),
            organization_id=org,
            user_id=uuid4(),
            user_roles=["member"],
            document_ids=passthrough,
        )
        assert out == passthrough


async def test_inventory_result_for_empty_scope_and_no_documents(
    db_session: AsyncSession,
) -> None:
    kwargs: dict[str, Any] = {
        "principal": _principal(),
        "organization_id": uuid4(),
        "user_id": uuid4(),
        "user_roles": ["admin"],
    }
    empty_scope = await si._build_scope_inventory_result(db_session, document_ids=[], **kwargs)
    assert empty_scope.total_count == 0 and empty_scope.listed_documents == []
    assert empty_scope.citations == [] and empty_scope.retrieved_chunks == []

    nothing_indexed = await si._build_scope_inventory_result(
        db_session, document_ids=None, **kwargs
    )
    assert nothing_indexed.total_count == 0 and nothing_indexed.listed_documents == []


async def test_inventory_lists_documents_without_chunks_and_orders_by_scope(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    first = Document(
        organization_id=org,
        uploaded_by_user_id=uuid4(),
        filename="b.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key="k1",
        status="indexed",
        page_count=1,
        chunk_count=2,
    )
    second = Document(
        organization_id=org,
        uploaded_by_user_id=uuid4(),
        filename="a.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key="k2",
        status="indexed",
    )
    db_session.add_all([first, second])
    await db_session.commit()
    result = await si._build_scope_inventory_result(
        db_session,
        principal=_principal(),
        organization_id=org,
        user_id=uuid4(),
        user_roles=["owner"],
        document_ids=[first.id, second.id],
    )
    # Scope order wins over the filename order of the query.
    assert [d.filename for d in result.listed_documents] == ["b.pdf", "a.pdf"]
    assert result.total_count == 2
    assert result.citations == [] and result.retrieved_chunks == []


def _inventory(total: int, docs: list[si.ScopeInventoryDocument], citations: int = 0) -> Any:
    return si.ScopeInventoryResult(
        total_count=total,
        listed_documents=docs,
        retrieved_chunks=[],
        citations=[object()] * citations,  # type: ignore[list-item]
    )


def test_answer_for_empty_scope_uses_label_or_default() -> None:
    labelled = si._build_scope_inventory_answer(
        inventory=_inventory(0, []),
        source_scope_result=SimpleNamespace(label="Legal"),  # type: ignore[arg-type]
    )
    assert labelled == "No indexed files were found in the selected scope (Legal)."
    default = si._build_scope_inventory_answer(
        inventory=_inventory(0, []),
        source_scope_result=SimpleNamespace(label=None),  # type: ignore[arg-type]
    )
    assert "All indexed files" in default


def test_answer_lists_details_pluralisation_and_truncation_note() -> None:
    docs = [
        si.ScopeInventoryDocument(uuid4(), "one.pdf", "pdf", 1, 1),
        si.ScopeInventoryDocument(uuid4(), "many.txt", "txt", 5, 7),
        si.ScopeInventoryDocument(uuid4(), "bare.docx", "docx", None, None),
    ]
    answer = si._build_scope_inventory_answer(
        inventory=_inventory(10, docs, citations=1),
        source_scope_result=SimpleNamespace(label="Policies"),  # type: ignore[arg-type]
    )
    lines = answer.split("\n")
    assert "includes 10 indexed file(s)" in lines[0]
    assert "- one.pdf (PDF, 1 page, 1 chunk)" in lines
    assert "- many.txt (TXT, 5 pages, 7 chunks)" in lines
    assert "- bare.docx (DOCX)" in lines
    assert "- Showing first 3 of 10 indexed files." in lines
    assert lines[-1] == "Citations reference the first indexed chunk for the listed files."

    complete = si._build_scope_inventory_answer(
        inventory=_inventory(3, docs),
        source_scope_result=SimpleNamespace(label="Policies"),  # type: ignore[arg-type]
    )
    assert "Showing first" not in complete and "Citations reference" not in complete
