"""Request-scoped marker for a consumed step-up token (0.9.0, R09-02).

``require_step_up`` sets the action name while the protected route runs; the audit service
adds ``step_up: true`` to every audit row written meanwhile. A separate module so the audit
service does not import the auth dependencies.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

_STEP_UP_ACTION: ContextVar[str | None] = ContextVar("rudix_step_up_action", default=None)


def current_step_up_action() -> str | None:
    return _STEP_UP_ACTION.get()


def mark_step_up(action: str) -> Token[str | None]:
    return _STEP_UP_ACTION.set(action)


def clear_step_up(token: Token[str | None]) -> None:
    try:
        _STEP_UP_ACTION.reset(token)
    except ValueError:  # pragma: no cover - teardown ran in another context; nothing leaks
        _STEP_UP_ACTION.set(None)
