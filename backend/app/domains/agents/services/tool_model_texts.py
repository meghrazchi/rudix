"""Model-facing texts of the document tools (R13-02).

``MODEL_DESCRIPTIONS`` holds the one sentence a model sees for each tool a ``tool_loop`` run
may offer; it is part of the cached static prefix, so a change here resets provider prompt
caches (the prefix snapshot test makes that a conscious change). ``ToolSpec.description``
stays the longer text for documentation, the admin catalogue, and MCP.

``RESULT_SUMMARY_SCHEMAS`` describes each tool's compact result: identifiers, titles, short
summaries, and scores, never full document text except the passages ``read_chunks`` returns
for the chunks the model asked for. Later result shaping and history compaction keep to it.
"""

from __future__ import annotations

from typing import Any

MODEL_DESCRIPTIONS: dict[str, str] = {
    "answer_from_context": (
        "Answer a question from the documents; returns grounded text, citations, confidence."
    ),
    "compare_documents": (
        "Compare two or more indexed documents; returns grounded text and citations."
    ),
    "explain_relation": (
        "Explain how two documents are connected: relation path with a reason per step."
    ),
    "get_document_detail": "Get one document's title, type, status, page and chunk counts.",
    "get_document_outline": (
        "Get a document's sections in order, each with its pages and first chunk ID."
    ),
    "get_related_documents": (
        "List documents related to a document (references, versions, similar) with reasons."
    ),
    "list_document_chunks": "List short previews of a document's chunks in order, with IDs.",
    "list_documents": "List accessible documents page by page: ID, title, type, status.",
    "read_chunks": "Read the text of chunks by ID (capped); use IDs from other tool results.",
    "search_documents": "Find documents by title text or status; returns IDs and titles.",
    "summarize_document": "Summarize one indexed document; returns grounded text and citations.",
}

_ID = {"type": "string", "format": "uuid"}
_TEXT = {"type": "string"}
_INT = {"type": "integer"}
_CITATIONS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "document_id": _ID,
            "chunk_id": _ID,
            "filename": _TEXT,
            "page_number": _INT,
            "score": {"type": "number"},
        },
    },
}
_CONFIDENCE = {
    "type": "object",
    "properties": {"score": {"type": "number"}, "category": _TEXT},
}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties}


def _list_of(item: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return _object({"items": {"type": "array", "items": _object(item)}, **extra})


_DOCUMENT_ROW = {"document_id": _ID, "filename": _TEXT, "file_type": _TEXT, "status": _TEXT}
_PAGING = {"total": _INT, "has_more": {"type": "boolean"}}

RESULT_SUMMARY_SCHEMAS: dict[str, dict[str, Any]] = {
    "answer_from_context": _object(
        {
            "response": _TEXT,
            "not_found": {"type": "boolean"},
            "citations": _CITATIONS,
            "confidence": _CONFIDENCE,
        }
    ),
    "compare_documents": _object(
        {
            "document_ids": {"type": "array", "items": _ID},
            "comparison": _TEXT,
            "not_found": {"type": "boolean"},
            "citations": _CITATIONS,
            "confidence": _CONFIDENCE,
        }
    ),
    "get_document_detail": _object(
        {"document": _object({**_DOCUMENT_ROW, "page_count": _INT, "chunk_count": _INT})}
    ),
    "explain_relation": _object(
        {
            "found": {"type": "boolean"},
            "hops": _INT,
            "documents": {
                "type": "array",
                "items": _object({"document_id": _ID, "filename": _TEXT}),
            },
            "steps": {
                "type": "array",
                "items": _object(
                    {
                        "from_document_id": _ID,
                        "to_document_id": _ID,
                        "relation_type": _TEXT,
                        "reason": _TEXT,
                    }
                ),
            },
        }
    ),
    "get_related_documents": _list_of(
        {
            "document_id": _ID,
            "filename": _TEXT,
            "relation_type": _TEXT,
            "reason": _TEXT,
            "score": {"type": "number"},
            "anchor": _TEXT,
        },
        next_offset=_INT,
        has_more={"type": "boolean"},
    ),
    "get_document_outline": _list_of(
        {
            "title": _TEXT,
            "first_chunk_id": _ID,
            "page_start": _INT,
            "page_end": _INT,
            "chunk_count": _INT,
        },
        document_id=_ID,
        filename=_TEXT,
        **_PAGING,
    ),
    "list_document_chunks": _list_of(
        {"chunk_id": _ID, "chunk_index": _INT, "page_number": _INT, "preview": _TEXT},
        document_id=_ID,
        next_offset=_INT,
        **_PAGING,
    ),
    "list_documents": _list_of(_DOCUMENT_ROW, next_offset=_INT, **_PAGING),
    "read_chunks": _list_of(
        {
            "chunk_id": _ID,
            "document_id": _ID,
            "filename": _TEXT,
            "page_number": _INT,
            "passage": _TEXT,
            "truncated": {"type": "boolean"},
        },
        unavailable_chunk_ids={"type": "array", "items": _ID},
        deferred_chunk_ids={"type": "array", "items": _ID},
        token_cap=_INT,
    ),
    "search_documents": _list_of(_DOCUMENT_ROW, next_offset=_INT, **_PAGING),
    "summarize_document": _object(
        {
            "document_id": _ID,
            "summary": _TEXT,
            "not_found": {"type": "boolean"},
            "citations": _CITATIONS,
            "confidence": _CONFIDENCE,
        }
    ),
}
