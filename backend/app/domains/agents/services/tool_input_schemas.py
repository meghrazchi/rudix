"""Input schemas of the tools a ``tool_loop`` run may offer the model (R13-01).

Each schema is the JSON Schema sent to the provider as the tool's ``parameters`` and the
contract the model's arguments are validated against before the executor runs anything.
Only the subset of JSON Schema used here is validated (``object`` with ``properties``,
``required`` and ``additionalProperties: false``; ``string`` with ``enum``, length bounds and
``format: uuid``; ``integer`` with bounds; ``boolean``; ``array`` with ``items`` and item
bounds), so no schema library is needed. The handlers keep their own checks.

Error messages name the argument and the rule only; they never echo the value, so they are
safe to return to the model and to log.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.domains.graph.schemas.document_relation_reads import DOCUMENT_TO_DOCUMENT_TYPES
from app.models.enums import DocumentStatus

# Documents being deleted or deleted are never listed to the model (``list_documents``).
HIDDEN_STATUSES = (
    DocumentStatus.delete_requested.value,
    DocumentStatus.deleting.value,
    DocumentStatus.deleted.value,
)
LISTABLE_STATUSES = tuple(
    status.value for status in DocumentStatus if status.value not in HIDDEN_STATUSES
)

# Relation types the document relation tools traverse (R14-09).
RELATION_TYPE_NAMES: tuple[str, ...] = tuple(t.value for t in DOCUMENT_TO_DOCUMENT_TYPES)

_UUID = {"type": "string", "format": "uuid"}
_TOP_K = {"type": "integer", "minimum": 1, "maximum": 50}
_RERANK = {"type": "boolean"}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 50}
_OFFSET = {"type": "integer", "minimum": 0, "maximum": 100_000}
_QUESTION = {"type": "string", "minLength": 1, "maxLength": 2000}
_DOCUMENT_IDS = {"type": "array", "items": _UUID, "maxItems": 20}


def _object(properties: dict[str, Any], *, required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


TOOL_INPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "search_documents": _object(
        {
            "query": {"type": "string", "maxLength": 512},
            "status": {"type": "string", "enum": [status.value for status in DocumentStatus]},
            "sort_by": {
                "type": "string",
                "enum": ["created_at", "updated_at", "filename", "status"],
            },
            "sort_order": {"type": "string", "enum": ["asc", "desc"]},
            "limit": _LIMIT,
            "offset": _OFFSET,
        }
    ),
    "get_document_detail": _object({"document_id": _UUID}, required=["document_id"]),
    "list_document_chunks": _object(
        {"document_id": _UUID, "limit": _LIMIT, "offset": _OFFSET}, required=["document_id"]
    ),
    "answer_from_context": _object(
        {
            "question": _QUESTION,
            "document_ids": _DOCUMENT_IDS,
            "top_k": _TOP_K,
            "rerank": _RERANK,
        },
        required=["question"],
    ),
    "summarize_document": _object(
        {"document_id": _UUID, "top_k": _TOP_K, "rerank": _RERANK}, required=["document_id"]
    ),
    "compare_documents": _object(
        {
            "question": _QUESTION,
            "document_ids": {**_DOCUMENT_IDS, "minItems": 2},
            "top_k": _TOP_K,
            "rerank": _RERANK,
        },
        required=["document_ids"],
    ),
    # R13-02: compact navigation tools.
    "list_documents": _object(
        {
            "status": {"type": "string", "enum": list(LISTABLE_STATUSES)},
            "limit": _LIMIT,
            "offset": _OFFSET,
        }
    ),
    "get_document_outline": _object(
        {
            "document_id": _UUID,
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "offset": _OFFSET,
        },
        required=["document_id"],
    ),
    "read_chunks": _object(
        {"chunk_ids": {"type": "array", "items": _UUID, "minItems": 1, "maxItems": 10}},
        required=["chunk_ids"],
    ),
    # R14-09: document relationship graph reads.
    "get_related_documents": _object(
        {
            "document_id": _UUID,
            "types": {
                "type": "array",
                "items": {"type": "string", "enum": list(RELATION_TYPE_NAMES)},
                "minItems": 1,
                "maxItems": len(RELATION_TYPE_NAMES),
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            "offset": {"type": "integer", "minimum": 0, "maximum": 200},
        },
        required=["document_id"],
    ),
    "explain_relation": _object(
        {
            "from_document_id": _UUID,
            "to_document_id": _UUID,
            "max_hops": {"type": "integer", "minimum": 1, "maximum": 3},
        },
        required=["from_document_id", "to_document_id"],
    ),
}


def input_schema_for(tool_name: str) -> dict[str, Any] | None:
    """The tool's input schema; ``None`` when the tool cannot be offered to the model."""
    return TOOL_INPUT_SCHEMAS.get(tool_name)


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _check_string(value: Any, schema: Mapping[str, Any], path: str) -> str | None:
    if not isinstance(value, str):
        return f"{path} must be a string"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path} must be one of the allowed values"
    if len(value) < int(schema.get("minLength", 0)):
        return f"{path} is too short"
    if "maxLength" in schema and len(value) > int(schema["maxLength"]):
        return f"{path} is too long"
    if schema.get("format") == "uuid" and not _is_uuid(value):
        return f"{path} must be a UUID"
    return None


def _check_integer(value: Any, schema: Mapping[str, Any], path: str) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return f"{path} must be an integer"
    if "minimum" in schema and value < int(schema["minimum"]):
        return f"{path} is below the minimum"
    if "maximum" in schema and value > int(schema["maximum"]):
        return f"{path} is above the maximum"
    return None


def _check_array(value: Any, schema: Mapping[str, Any], path: str) -> str | None:
    if not isinstance(value, list):
        return f"{path} must be an array"
    if len(value) < int(schema.get("minItems", 0)):
        return f"{path} has too few items"
    if "maxItems" in schema and len(value) > int(schema["maxItems"]):
        return f"{path} has too many items"
    items = schema.get("items")
    if isinstance(items, Mapping):
        for index, item in enumerate(value):
            error = validate_value(item, items, f"{path}[{index}]")
            if error is not None:
                return error
    return None


def _check_object(value: Any, schema: Mapping[str, Any], path: str) -> str | None:
    if not isinstance(value, dict):
        return f"{path} must be an object"
    properties: Mapping[str, Any] = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in value:
            return f"{path}.{name} is required"
    for name, item in value.items():
        child = properties.get(name)
        if child is None:
            if schema.get("additionalProperties", True) is False:
                return f"{path} has an unsupported argument"
            continue
        error = validate_value(item, child, f"{path}.{name}")
        if error is not None:
            return error
    return None


def validate_value(value: Any, schema: Mapping[str, Any], path: str = "arguments") -> str | None:
    """A safe error message when ``value`` breaks ``schema``; ``None`` when it is valid."""
    kind = schema.get("type")
    if kind == "object":
        return _check_object(value, schema, path)
    if kind == "string":
        return _check_string(value, schema, path)
    if kind == "integer":
        return _check_integer(value, schema, path)
    if kind == "boolean":
        return None if isinstance(value, bool) else f"{path} must be a boolean"
    if kind == "array":
        return _check_array(value, schema, path)
    return None
