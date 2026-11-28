"""OpenAPI examples for the public chat schemas (R09-07; docs/29).

Additive only: ``json_schema_extra`` adds ``examples`` to the JSON schema and changes no
validation. Ids, text, and scores are illustrative.
"""

from __future__ import annotations

from typing import Any

from pydantic import ConfigDict

EXAMPLE_SESSION_ID = "3b2c1a90-5d4e-4f6a-8b7c-9d0e1f2a3b4c"
EXAMPLE_MESSAGE_ID = "c4d5e6f7-0a1b-4c2d-8e3f-4a5b6c7d8e9f"
EXAMPLE_DOCUMENT_ID = "7d0f3c1e-2b4a-4e8f-9c61-0a5b2d3e4f10"
EXAMPLE_CHUNK_ID = "e1f2a3b4-c5d6-4e7f-8a9b-0c1d2e3f4a5b"

CHAT_QUERY_REQUEST_CONFIG = ConfigDict(
    json_schema_extra={
        "examples": [
            {"question": "How many days of annual leave do employees get?"},
            {
                "question": "Summarise the travel policy.",
                "chat_session_id": EXAMPLE_SESSION_ID,
                "document_ids": [EXAMPLE_DOCUMENT_ID],
                "top_k": 5,
                "rerank": True,
            },
        ]
    }
)

EXAMPLE_CITATION: dict[str, Any] = {
    "citation_id": "1",
    "document_id": EXAMPLE_DOCUMENT_ID,
    "chunk_id": EXAMPLE_CHUNK_ID,
    "filename": "employee-handbook.pdf",
    "page_number": 4,
    "score": 0.91,
    "text_snippet": "Employees receive twenty days of annual leave.",
}

CHAT_CITATION_RESPONSE_CONFIG = ConfigDict(json_schema_extra={"examples": [EXAMPLE_CITATION]})

CHAT_QUERY_RESPONSE_CONFIG = ConfigDict(
    json_schema_extra={
        "examples": [
            {
                "chat_session_id": EXAMPLE_SESSION_ID,
                "message_id": EXAMPLE_MESSAGE_ID,
                "answer": "Employees receive twenty days of annual leave [1].",
                "confidence_score": 0.86,
                "confidence_category": "high",
                "confidence_explanation": {
                    "top_similarity": 0.91,
                    "average_similarity": 0.84,
                    "top_rerank_score": 0.88,
                    "citation_support_score": 0.9,
                    "citation_validation_score": 1.0,
                    "citation_coverage_score": 1.0,
                    "retrieval_agreement_score": 0.8,
                    "raw_score": 0.86,
                    "citation_validation_multiplier": 1.0,
                    "not_found_penalty_multiplier": 1.0,
                    "no_context": False,
                    "not_found_signal": False,
                    "weights": {"similarity": 0.4, "citations": 0.6},
                    "thresholds": {"high": 0.75, "medium": 0.5},
                },
                "not_found": False,
                "citations": [EXAMPLE_CITATION],
                "debug": {
                    "latencies_ms": {"retrieval": 42, "generation": 910, "total": 1003},
                    "retrieval_count": 8,
                    "selected_count": 3,
                    "rerank_applied": True,
                },
                "created_at": "2026-11-28T10:16:00Z",
            }
        ]
    }
)
