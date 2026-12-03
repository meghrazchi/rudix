"""Validation of the tool calls a model asks for in a ``tool_loop`` run (R13-01).

Every call is checked before the executor sees it:

1. the tool must be in the run's selected tool set (an unknown name, or a registered tool
   outside the set, is rejected the same way, so the model learns nothing about the
   registry);
2. the arguments must be a JSON object;
3. identity arguments (``tool_argument_guard``): a UUID naming an organization or a user
   other than the principal's is a cross-identity attempt: the run fails with
   ``authorization_failed`` (no second chance). An identity argument that is not a UUID
   string (null, a number, an object, or a free-text value such as a display name) is a
   validation error instead, answered to the model like other invalid arguments. An
   identity argument naming the principal's own organization or user is dropped, since the
   executor takes both from the principal (R13-05 added user identifiers);
4. the arguments must match the tool's input schema.

Rejections carry a typed ``ToolError`` whose message never echoes the arguments.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.agents.schemas import ToolError, ToolErrorCode
from app.domains.agents.services.tool_argument_guard import (
    ORGANIZATION_ARGUMENT_KEYS,
    identity_problem,
    without_identity_keys,
)
from app.domains.agents.services.tool_input_schemas import validate_value
from app.domains.ai.providers.protocols import ProviderToolCall

__all__ = ["ORGANIZATION_ARGUMENT_KEYS", "CheckedCall", "check_tool_call", "tool_error_message"]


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


def check_tool_call(
    call: ProviderToolCall,
    *,
    schemas: Mapping[str, Mapping[str, Any]],
    organization_id: str,
    user_id: str,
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
    identity = identity_problem(parsed, organization_id=organization_id, user_id=user_id)
    if identity is not None:
        return CheckedCall(call=call, error=_error(*identity))
    arguments = without_identity_keys(parsed)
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
