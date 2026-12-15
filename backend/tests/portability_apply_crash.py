"""Crash injection for the apply tests: a hard stop on the Nth checkpoint write."""

from __future__ import annotations

import pytest

from app.domains.portability.services.apply.progress import Control


class Crash(BaseException):
    """A hard stop (the worker died): not an ``Exception``, so nothing handles it."""


def fail_on_call(monkeypatch: pytest.MonkeyPatch, call: int, error: BaseException) -> None:
    original = Control.batch_done
    seen = {"n": 0}

    async def wrapped(self: Control, state: object, *, rows: int = 0) -> None:
        seen["n"] += 1
        if seen["n"] == call:
            raise error
        await original(self, state, rows=rows)  # type: ignore[arg-type]

    monkeypatch.setattr(Control, "batch_done", wrapped)
