"""Reasons why an automation or one of its runs stops. Codes only, never document text."""

from __future__ import annotations

from typing import Any


class AutomationError(Exception):
    """A refused request. The HTTP layer turns it into the usual error answer."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class RunStopped(Exception):
    """This run ends here without a result; not a failure and not tried again.

    ``pause`` pauses the automation with the same code."""

    def __init__(self, code: str, *, status: str = "skipped", pause: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.pause = pause


class RunFailed(Exception):
    """This run failed; ``retry`` says whether trying again can help."""

    def __init__(self, code: str, *, retry: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.retry = retry


class LeaseLost(Exception):
    """Another worker owns the run now, or it was cancelled: write nothing."""


class CostLimit(Exception):
    """The run used what one run may cost: show what is complete and stop thinking."""
