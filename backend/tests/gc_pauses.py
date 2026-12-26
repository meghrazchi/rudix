"""Keep garbage collection pauses out of the tests.

The suite imports the whole application and leaves millions of long-lived objects behind.
A full collection walks all of them, so its pause grows during a run to several seconds and
can use up the timeout of whatever test it interrupts. Between two test modules this
collects what is garbage and freezes the rest: later collections skip frozen objects, so
they only look at what the current module created.
"""

from __future__ import annotations

import gc

import pytest


def settle() -> None:
    """Collect the garbage, then keep the survivors out of later collections."""
    gc.collect()
    gc.freeze()


def leaves_module(item: pytest.Item, nextitem: pytest.Item | None) -> bool:
    """Whether ``item`` is the last test of its module, with more tests to come."""
    return nextitem is not None and nextitem.path != item.path
