"""OpenAPI examples for the public document schemas (R09-07; docs/29).

Additive only: ``json_schema_extra`` adds ``examples`` to the JSON schema and changes no
validation. Ids, names, and timestamps are illustrative.
"""

from __future__ import annotations

from pydantic import ConfigDict

EXAMPLE_DOCUMENT_ID = "7d0f3c1e-2b4a-4e8f-9c61-0a5b2d3e4f10"

UPLOAD_DOCUMENT_RESPONSE_CONFIG = ConfigDict(
    json_schema_extra={
        "examples": [
            {
                "document_id": EXAMPLE_DOCUMENT_ID,
                "filename": "employee-handbook.pdf",
                "status": "uploaded",
                "queue_status": "queued",
                "checksum": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
                "message": "Document uploaded and queued for processing.",
                "collection_assigned": False,
                "duplicate_detected": False,
                "duplicate_document_id": None,
            }
        ]
    }
)

DOCUMENT_STATUS_RESPONSE_CONFIG = ConfigDict(
    json_schema_extra={
        "examples": [
            {
                "document_id": EXAMPLE_DOCUMENT_ID,
                "status": "indexed",
                "graph_extraction_status": None,
                "error_message": None,
                "error_details": None,
                "updated_at": "2026-11-28T10:15:00Z",
            }
        ]
    }
)

DELETE_DOCUMENT_RESPONSE_CONFIG = ConfigDict(
    json_schema_extra={
        "examples": [
            {
                "document_id": EXAMPLE_DOCUMENT_ID,
                "status": "delete_requested",
                "hold_reason": None,
            }
        ]
    }
)
