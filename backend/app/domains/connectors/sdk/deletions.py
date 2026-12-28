"""For adapters that find deletions themselves: what was known and is not listed any more.

The engine checks a full pass that misses far too much and holds the deletions back, but it
believes every deletion a delta reports. A short or empty answer without an error would then
remove everything. So a delta that misses this much reports none of it and asks for a full pass.
"""

from __future__ import annotations

_MANY = 20


def is_too_much_missing(missing: int, known: int) -> bool:
    """At least twenty, and at least half of what was known."""
    return missing >= _MANY and missing * 2 >= known
