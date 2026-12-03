"""Exceptions a tool handler raises for a safe, typed failure (R14-09)."""

from __future__ import annotations


class ToolUnavailableError(Exception):
    """A backing service the tool needs is off or unreachable (``tool_unavailable``).

    The message is never returned to the caller; the executor answers with a generic safe
    message, so handlers may name the service for logs without exposing details.
    """
