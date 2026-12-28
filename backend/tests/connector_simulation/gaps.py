"""Wanted results the product does not reach yet: strict expected failures, with the reason.

An entry that starts to pass fails the suite, so the list cannot get old.
"""

from __future__ import annotations

from typing import Any

import pytest

# Scenario -> reason and the connectors it holds for ("*": all of them).
GAPS: dict[str, tuple[str, frozenset[str]]] = {}


def gap(scenario: str, key: str) -> str | None:
    reason, keys = GAPS.get(scenario, ("", frozenset()))
    return reason if keys & {"*", key} else None


def expected_failure(scenario: str, key: str) -> Any:
    reason = gap(scenario, key)
    if reason is None:
        return key
    return pytest.param(
        key, marks=pytest.mark.xfail(strict=True, raises=BaseException, reason=reason)
    )
