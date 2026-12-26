"""Garbage collection between test modules (``tests/gc_pauses.py``)."""

from __future__ import annotations

import gc
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.gc_pauses import leaves_module, settle


class _Node:
    def __init__(self) -> None:
        self.me = self


def _item(path: str) -> Any:
    return SimpleNamespace(path=Path(path))


def test_settle_frees_cycles_and_freezes_the_survivors() -> None:
    survivor = _Node()
    node = _Node()
    freed = weakref.ref(node)
    del node
    settle()
    assert freed() is None
    assert gc.get_freeze_count() > 0
    assert not any(found is survivor for found in gc.get_objects())


@pytest.mark.parametrize(
    ("following", "expected"),
    [("a.py", False), ("b.py", True), (None, False)],
)
def test_settles_only_between_modules(following: str | None, expected: bool) -> None:
    nextitem = _item(following) if following else None
    assert leaves_module(_item("a.py"), nextitem) is expected
