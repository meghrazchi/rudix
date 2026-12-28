"""Offsets and page sizes of a list whose rows can be too large for one answer.

A page that is too large is asked for again in smaller pages. A single row that is still too
large is passed over: it stays as it was, and the others go on.
"""

from __future__ import annotations


def page_sizes(full: int) -> list[int]:
    """Page sizes to try, the largest first; each divides the one before."""
    return sorted({full, 1, *([10] if full % 10 == 0 else [])}, reverse=True)


def size_at(offset: int, full: int) -> int:
    """The largest page that starts at ``offset``."""
    return next(size for size in page_sizes(full) if offset % size == 0)


def after_too_large(
    offset: int, size: int, full: int, *, more: bool
) -> tuple[int, int | None] | None:
    """Where to go on, with the size when it is a smaller one; None at the end of the list."""
    if size > 1:
        return offset, next(value for value in page_sizes(full) if value < size)
    return (offset + 1, None) if more else None
