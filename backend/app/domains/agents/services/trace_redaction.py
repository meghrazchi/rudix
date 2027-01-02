"""Redaction helpers for agent trace timelines (F174, R13-02).

Raw-content keys are redacted at any depth (nested dicts and lists), so tool results that
carry document text in nested rows, such as ``read_chunks`` ``items[].passage``, never reach a
shared or redact-raw-content trace.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.domains.agents.services.trace_service import RetentionPolicySnapshot

REDACTED = "[redacted]"
_SENSITIVE_KEYS = frozenset(
    {"secret", "token", "password", "api_key", "key", "access_token", "refresh_token"}
)
_MAX_DEPTH = 6
STEP_RAW_CONTENT_KEYS = frozenset(
    {"raw_content", "document_text", "page_text", "chunk_text", "passage", "body"}
)
TOOL_RAW_CONTENT_KEYS = frozenset(
    {"content", "text", "raw_text", "document_content", "chunk_text", "passage", "body"}
)


def scrub_sensitive_keys(obj: Any, depth: int = 0) -> Any:
    """Recursively replace values whose key name is in _SENSITIVE_KEYS."""
    if depth > _MAX_DEPTH or not isinstance(obj, dict):
        return obj
    result: dict[str, Any] = {}
    for k, v in obj.items():
        if k.lower() in _SENSITIVE_KEYS:
            result[k] = REDACTED
        elif isinstance(v, dict):
            result[k] = scrub_sensitive_keys(v, depth + 1)
        elif isinstance(v, list):
            result[k] = [
                scrub_sensitive_keys(item, depth + 1) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            result[k] = v
    return result


def redact_keys_deep(obj: Any, keys: frozenset[str], depth: int = 0) -> Any:
    """Replace the values of ``keys`` at any depth in dicts and lists.

    Past the depth limit a whole nested container is redacted rather than left as is."""
    if isinstance(obj, dict):
        if depth > _MAX_DEPTH:
            return REDACTED
        return {
            k: REDACTED if k.lower() in keys else redact_keys_deep(v, keys, depth + 1)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        if depth > _MAX_DEPTH:
            return REDACTED
        return [redact_keys_deep(item, keys, depth + 1) for item in obj]
    return obj


def redact_step_inputs(inputs: dict[str, Any], policy: RetentionPolicySnapshot) -> dict[str, Any]:
    result = dict(scrub_sensitive_keys(inputs))
    if policy.redact_prompts:
        for prompt_key in ("prompt", "query", "question", "system_prompt", "user_prompt"):
            if prompt_key in result:
                result[prompt_key] = REDACTED
    return result


def redact_step_outputs(outputs: dict[str, Any], policy: RetentionPolicySnapshot) -> dict[str, Any]:
    result = dict(scrub_sensitive_keys(outputs))
    if policy.redact_prompts:
        for key in ("llm_response", "raw_llm_output", "completion"):
            if key in result:
                result[key] = REDACTED
    if policy.redact_raw_content:
        result = redact_keys_deep(result, STEP_RAW_CONTENT_KEYS)
    return result


def redact_tool_call(
    arguments: dict[str, Any],
    output: dict[str, Any],
    policy: RetentionPolicySnapshot,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if policy.redact_tool_arguments:
        arguments = {"redacted": True}
    else:
        arguments = dict(scrub_sensitive_keys(arguments))
    output = dict(scrub_sensitive_keys(output))
    if policy.redact_raw_content:
        output = redact_keys_deep(output, TOOL_RAW_CONTENT_KEYS)
    return arguments, output
