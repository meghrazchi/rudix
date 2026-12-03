"""Validation of the tool calls a model asks for in a ``tool_loop`` run (R13-01).

Every call is checked before the executor sees it:

1. the tool must be in the run's selected tool set (an unknown name, or a registered tool
   outside the set, is rejected the same way, so the model learns nothing about the
   registry);
2. the arguments must be a JSON object;
3. an argument whose value is a UUID naming an organization other than the principal's is
   a cross-tenant attempt: the run fails with ``authorization_failed`` (no second chance).
   An organization argument that is not a UUID string (null, a number, an object, or a
   free-text value such as the organization's display name) is a validation error instead,
   answered to the model like other invalid arguments. An organization argument naming the
   principal's own organization is dropped, since the executor takes the organization from
   the principal;
4. the arguments must match the tool's input schema.

Rejections carry a typed ``ToolError`` whose message never echoes the arguments.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.agents.schemas import ToolError, ToolErrorCode
from app.domains.agents.services.tool_input_schemas import validate_value
from app.domains.ai.providers.protocols import ProviderToolCall

# Argument names that select a tenant; the model never chooses the organization.
ORGANIZATION_ARGUMENT_KEYS: frozenset[str] = frozenset(
    {"organization_id", "org_id", "organization", "tenant_id"}
)


@dataclass(frozen=True)
class CheckedCall:
    """A provider tool call after validation: ``arguments`` when valid, else ``error``."""

    call: ProviderToolCall
    arguments: dict[str, Any] | None = None
    error: ToolError | None = None

    @property
    def is_valid(self) -> bool:
        return self.error is None

    @property
    def is_cross_organization(self) -> bool:
        return self.error is not None and self.error.code is ToolErrorCode.authorization_failed


def _error(code: ToolErrorCode, message: str) -> ToolError:
    return ToolError(code=code, safe_message=message, retryable=False)


def _as_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None


def _organization_problem(value: Any, organization_id: str) -> ToolErrorCode | None:
    """The error an organization key anywhere in ``value`` causes, if any.

    A UUID string naming another organization is a cross-tenant attempt
    (``authorization_failed``); any other value that is not the principal's organization ID
    (null, a number, a boolean, an object, a non-UUID string such as a display name) is a
    malformed argument (``validation_failed``, retryable by the model). A cross-tenant
    value wins over a malformed one.
    """
    found: ToolErrorCode | None = None
    if isinstance(value, dict):
        items: list[Any] = []
        for key, item in value.items():
            if str(key).strip().lower() not in ORGANIZATION_ARGUMENT_KEYS:
                items.append(item)
            elif not isinstance(item, str) or not item.strip():
                found = ToolErrorCode.validation_failed
                items.append(item)
            elif item.strip().lower() == organization_id.strip().lower():
                continue
            elif (named := _as_uuid(item)) is None:
                found = ToolErrorCode.validation_failed
            elif named != _as_uuid(organization_id):
                return ToolErrorCode.authorization_failed
    elif isinstance(value, list):
        items = value
    else:
        return None
    for item in items:
        problem = _organization_problem(item, organization_id)
        if problem is ToolErrorCode.authorization_failed:
            return problem
        found = found or problem
    return found


def _without_organization_keys(arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in arguments.items()
        if str(key).strip().lower() not in ORGANIZATION_ARGUMENT_KEYS
    }


def check_tool_call(
    call: ProviderToolCall,
    *,
    schemas: Mapping[str, Mapping[str, Any]],
    organization_id: str,
) -> CheckedCall:
    """Validate one provider tool call against the run's tool set and schemas."""
    schema = schemas.get(call.name)
    if schema is None:
        return CheckedCall(
            call=call,
            error=_error(ToolErrorCode.tool_unavailable, "Tool is not available in this run."),
        )
    try:
        parsed = json.loads(call.arguments or "{}")
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return CheckedCall(
            call=call,
            error=_error(ToolErrorCode.validation_failed, "Tool arguments must be a JSON object."),
        )
    organization_problem = _organization_problem(parsed, organization_id)
    if organization_problem is ToolErrorCode.authorization_failed:
        return CheckedCall(
            call=call,
            error=_error(
                ToolErrorCode.authorization_failed,
                "Cross-organization tool access is not allowed.",
            ),
        )
    if organization_problem is ToolErrorCode.validation_failed:
        return CheckedCall(
            call=call,
            error=_error(
                ToolErrorCode.validation_failed,
                "Invalid tool arguments: an organization value must be an organization ID.",
            ),
        )
    arguments = _without_organization_keys(parsed)
    problem = validate_value(arguments, schema)
    if problem is not None:
        return CheckedCall(
            call=call,
            error=_error(ToolErrorCode.validation_failed, f"Invalid tool arguments: {problem}."),
        )
    return CheckedCall(call=call, arguments=arguments)


def tool_error_message(error: ToolError) -> str:
    """The ``tool`` message content that tells the model a call failed (no internals)."""
    return json.dumps(
        {"error": {"code": error.code.value, "message": error.safe_message}},
        ensure_ascii=False,
    )
