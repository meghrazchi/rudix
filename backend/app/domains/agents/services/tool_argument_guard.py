"""Identity arguments of tool calls (R13-01, extended to user identifiers in R13-05).

A tool call never chooses its tenant or the user it acts for: the executor takes the
organization and the user from the authenticated principal. An argument whose key names an
organization (``organization_id``, ``org_id``, ``organization``, ``tenant_id``) or a user
(``user_id``, ``principal_id``, ``actor_id``, ``requested_by_user_id``,
``on_behalf_of_user_id``, ``impersonate_user_id``), at any depth, is checked against the
principal:

- a UUID naming another organization or user is a cross-identity attempt
  (``authorization_failed``);
- any other value that is not the principal's own ID (null, a number, an object, a non-UUID
  string such as a display name or an email) is malformed (``validation_failed``);
- the principal's own ID is accepted, and top-level identity keys are dropped before the
  handler runs (the handler reads the principal).

A cross-identity value wins over a malformed one. Errors never echo the argument values.
The ``tool_loop`` checks model-chosen arguments with these rules before the executor runs.

``ensure_call_context`` is the executor's own check on every surface: the call's user is the
principal's, the tool is open on the call's surface (``ToolSpec.surfaces``), and a
side-effect tool never runs through MCP unless ``mcp_side_effect_approved`` is set.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolSpec,
    ToolSurface,
)

ORGANIZATION_ARGUMENT_KEYS: frozenset[str] = frozenset(
    {"organization_id", "org_id", "organization", "tenant_id"}
)
USER_ARGUMENT_KEYS: frozenset[str] = frozenset(
    {
        "user_id",
        "principal_id",
        "actor_id",
        "requested_by_user_id",
        "on_behalf_of_user_id",
        "impersonate_user_id",
    }
)
IDENTITY_ARGUMENT_KEYS: frozenset[str] = ORGANIZATION_ARGUMENT_KEYS | USER_ARGUMENT_KEYS

CROSS_IDENTITY_MESSAGE = "Cross-organization tool access is not allowed."
CROSS_USER_MESSAGE = "Tool calls cannot act for another user."
MALFORMED_IDENTITY_MESSAGE = (
    "Invalid tool arguments: organization and user values are supplied by the platform."
)


def _as_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        return None


def _normalized(key: object) -> str:
    return str(key).strip().lower()


def _value_problem(item: Any, own: str) -> ToolErrorCode | None:
    if not isinstance(item, str) or not item.strip():
        return ToolErrorCode.validation_failed
    if item.strip().lower() == own.strip().lower():
        return None
    named = _as_uuid(item)
    if named is None:
        return ToolErrorCode.validation_failed
    if named != _as_uuid(own):
        return ToolErrorCode.authorization_failed
    return None


def identity_problem(
    value: Any, *, organization_id: str, user_id: str
) -> tuple[ToolErrorCode, str] | None:
    """The error an identity key anywhere in ``value`` causes, with its safe message."""
    found: tuple[ToolErrorCode, str] | None = None
    if isinstance(value, dict):
        items: list[Any] = []
        for key, item in value.items():
            name = _normalized(key)
            if name in ORGANIZATION_ARGUMENT_KEYS:
                own, cross_message = organization_id, CROSS_IDENTITY_MESSAGE
            elif name in USER_ARGUMENT_KEYS:
                own, cross_message = user_id, CROSS_USER_MESSAGE
            else:
                items.append(item)
                continue
            problem = _value_problem(item, own)
            if problem is ToolErrorCode.authorization_failed:
                return problem, cross_message
            if problem is not None:
                found = (problem, MALFORMED_IDENTITY_MESSAGE)
                items.append(item)
    elif isinstance(value, list):
        items = value
    else:
        return None
    for item in items:
        problem_found = identity_problem(item, organization_id=organization_id, user_id=user_id)
        if problem_found is not None and problem_found[0] is ToolErrorCode.authorization_failed:
            return problem_found
        found = found or problem_found
    return found


def without_identity_keys(arguments: dict[str, Any]) -> dict[str, Any]:
    """``arguments`` without top-level identity keys (the platform supplies them)."""
    return {
        key: value
        for key, value in arguments.items()
        if _normalized(key) not in IDENTITY_ARGUMENT_KEYS
    }


def _same_identity(left: str, right: str | None) -> bool:
    if right is None:
        return False
    left_uuid, right_uuid = _as_uuid(left), _as_uuid(right)
    if left_uuid is not None and right_uuid is not None:
        return left_uuid == right_uuid
    return left.strip() == right.strip()


def ensure_call_context(spec: ToolSpec, call: ToolCall, principal: AuthenticatedPrincipal) -> None:
    """Raise ``AuthorizationError`` when the call's user, surface, or effect is not allowed."""
    if not _same_identity(call.user_id, principal.user_id):
        raise AuthorizationError("Tool call user does not match the principal")
    if call.surface not in spec.surfaces:
        raise AuthorizationError("Tool is not exposed on this surface")
    if (
        call.surface is ToolSurface.mcp
        and spec.effect_policy is ToolEffectPolicy.side_effect
        and not spec.mcp_side_effect_approved
    ):
        raise AuthorizationError("Side-effect tools are not exposed through MCP")
