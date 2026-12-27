"""Wanted results the product does not reach yet: strict expected failures, with the reason.

An entry that starts to pass fails the suite, so the list cannot get old.
"""

from __future__ import annotations

from typing import Any

import pytest

ENGINE = "needs the sync engine to "
ONE_OUTAGE = (
    f"{ENGINE}retry a page after a short outage; today the run fails and the next one works"
)
NEVER_ENDING = f"{ENGINE}limit the time of a whole provider call; today only each read is limited"
ENDLESS = f"{ENGINE}notice a page cursor that repeats; the connector follows it forever"

# Connectors that reach the wanted result on their own.
DONE = {
    # Slack keeps what it read before the outage and asks again on the next page; the Microsoft
    # connector asks up to three times.
    "one_outage": frozenset({"slack", "microsoft-sharepoint-onedrive"}),
}
# Scenario -> reason and the connectors it holds for ("*": all but those in ``DONE``).
GAPS: dict[str, tuple[str, frozenset[str]]] = {
    "one_outage": (ONE_OUTAGE, frozenset({"*"})),
    "never_ending_answer": (NEVER_ENDING, frozenset({"*"})),
    "endless_pages": (ENDLESS, frozenset({"microsoft-sharepoint-onedrive"})),
}


def gap(scenario: str, key: str) -> str | None:
    reason, keys = GAPS.get(scenario, ("", frozenset()))
    if key in DONE.get(scenario, ()):
        return None
    return reason if keys & {"*", key} else None


def expected_failure(scenario: str, key: str) -> Any:
    reason = gap(scenario, key)
    if reason is None:
        return key
    return pytest.param(
        key, marks=pytest.mark.xfail(strict=True, raises=BaseException, reason=reason)
    )
