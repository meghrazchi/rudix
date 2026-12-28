"""Writes ``docs/connectors/TEST_COVERAGE.md`` from what the tests are really run with.

    make connector-coverage

A cell comes from the parameters of the test, not from a list kept by hand, and the suite fails
when one of these tests fails, so "yes" means that it passed.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_simulation import test_changes, test_check, test_customers, test_trouble
from tests.connector_simulation.gaps import gap
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import Arrives

PATH = Path(__file__).parents[3] / "docs" / "connectors" / "TEST_COVERAGE.md"


class Scenario(NamedTuple):
    title: str
    test: Callable[..., Any]
    # Key in ``unsupported`` and ``GAPS``.
    name: str = ""
    # Value of a second parameter: the kind of change, outage, or strange page.
    case: str = ""


_SIGN_IN = "Sign-in: address, scopes, state, PKCE, and code, or a key"
GROUPS: dict[str, list[Scenario]] = {
    "Sign-in and setup": [
        Scenario(_SIGN_IN, test_customers.test_sign_in_and_sign_out),
        Scenario(
            "Disconnect gives the token back", test_customers.test_sign_in_and_sign_out, "revoke"
        ),
        Scenario(
            "A refused code or key makes no connection",
            test_customers.test_refused_code_makes_no_connection,
        ),
        Scenario("Sources to choose from", test_customers.test_sources_to_choose_from, "sources"),
        Scenario(
            "Expired token: refreshed once, sync goes on",
            test_trouble.test_expired_token_is_refreshed_once,
            "refresh",
        ),
        Scenario(
            "Token about to expire: refreshed before use",
            test_trouble.test_token_about_to_expire_is_refreshed_first,
            "refresh",
        ),
        Scenario(
            "Access revoked: clear message, nothing lost, works after a new sign-in",
            test_trouble.test_revoked_access_asks_to_sign_in,
        ),
        Scenario("Check connection: healthy", test_check.test_healthy_connection),
        Scenario("Check connection: revoked", test_check.test_revoked_access),
        Scenario("Check connection: service in trouble", test_check.test_service_in_trouble),
        Scenario("Check connection: service is busy", test_check.test_busy_service, "rate_limit"),
    ],
    "What is synced": [
        Scenario(
            "First sync over several pages: items, texts, files, readers",
            test_changes.test_first_sync_finds_everything,
        ),
        Scenario(
            "Second sync without changes: nothing written or read again",
            test_changes.test_quiet_syncs_do_nothing,
        ),
        Scenario("Changed text", test_changes.test_change_arrives, "edit", "edit"),
        Scenario("New item", test_changes.test_change_arrives, "new", "new"),
        Scenario("New name", test_changes.test_change_arrives, "rename", "rename"),
        Scenario("Moved item", test_changes.test_change_arrives, "move", "move"),
        Scenario("Deleted item", test_changes.test_change_arrives, "delete", "delete"),
        Scenario("Lost permission", test_changes.test_change_arrives, "access_lost", "access_lost"),
        Scenario(
            "Closed to some readers between the listing and the download",
            test_changes.test_text_that_is_closed_meanwhile,
            "narrows",
        ),
        Scenario(
            "Two organizations at the same time", test_customers.test_two_customers_at_the_same_time
        ),
        Scenario(
            "Arabic, Persian, emoji, and long names", test_trouble.test_names_and_texts_of_the_world
        ),
        Scenario("Missing optional fields", test_trouble.test_missing_optional_fields),
        Scenario(
            "Unreadable, too large, and odd items",
            test_trouble.test_one_bad_item_does_not_stop_the_rest,
            "odd_item",
        ),
        *(
            Scenario(title, test_trouble.test_a_hostile_text_stops_nobody, "", kind)
            for title, kind in (
                ("A text with a character number of 5,000 digits", "number"),
                ("A text cut in the middle of an emoji", "half"),
                ("A text with 400 tags that never end", "tags"),
            )
        ),
    ],
    "Interruptions": [
        Scenario(
            "Worker stopped before every page: goes on from the cursor",
            test_changes.test_stop_and_go_on,
        ),
        Scenario(
            "The same, with changes in between", test_changes.test_stop_and_go_on_with_changes
        ),
        *(
            Scenario(title, test_trouble.test_outage, "outage", kind)
            for title, kind in (
                ("HTTP 500", "500"),
                ("HTTP 503", "503"),
                ("Timeout", "timeout"),
                ("Connection refused", "refused"),
                ("Connection broken", "broken"),
                ("Answer cut off", "cut_off"),
                ("HTML page instead of an answer", "html"),
            )
        ),
        Scenario(
            "One short outage does not fail the run",
            test_trouble.test_one_outage_does_not_fail_the_run,
            "one_outage",
        ),
        Scenario(
            "503 at every kind of call", test_trouble.test_trouble_at_every_kind_of_call, "", "503"
        ),
        Scenario(
            "Rate limit at every kind of call",
            test_trouble.test_trouble_at_every_kind_of_call,
            "",
            "limit",
        ),
        Scenario(
            "Short rate limit: waited out",
            test_trouble.test_short_limit_is_waited_out,
            "short_limit",
        ),
        Scenario(
            "Long rate limit: the run is put off",
            test_trouble.test_long_limit_puts_the_run_off,
            "rate_limit",
        ),
        Scenario("Very slow answers", test_trouble.test_slow_service_is_waited_for),
        Scenario(
            "An answer that never ends",
            test_trouble.test_answer_that_never_ends,
            "never_ending_answer",
        ),
    ],
    "Strange lists": [
        Scenario(
            "The same page again and again", test_trouble.test_endless_pages_end, "endless_pages"
        ),
        Scenario(
            "An empty page with a next page",
            test_trouble.test_strange_page,
            "empty_page",
            "empty_page",
        ),
        Scenario(
            "One item on two pages",
            test_trouble.test_strange_page,
            "repeated_item",
            "repeated_item",
        ),
    ],
}
_WHEN = {Arrives.next: "yes", Arrives.second: "yes (second)", Arrives.full: "yes (full)"}
_NO_SOURCES = "the choices are typed in, there is no list to choose from"
_NO_REVOCATION = "the provider documents no address that takes a token back"
_NOT_ASKED_AGAIN = (
    "the connector does not ask for the readers again when it reads the text, so a restriction in "
    "that moment arrives with a later sync"
)
_NO_EXPIRY = "the provider does not say when a token expires"


def _values(mark: Any) -> list[tuple[Any, ...]]:
    return [
        tuple(entry) if isinstance(entry, tuple) else tuple(getattr(entry, "values", (entry,)))
        for entry in mark.args[1]
    ]


def runs(scenario: Scenario, key: str) -> bool:
    """Whether the test has this connector, and this case, among its parameters."""
    wanted = {key, scenario.case} - {""}
    offered = {
        value
        for mark in getattr(scenario.test, "pytestmark", [])
        if mark.name == "parametrize"
        for values in _values(mark)
        if len(values) == 1 or key in values
        for value in values
    }
    return wanted <= offered


def reason_against(scenario: Scenario, key: str) -> str | None:
    simulation = SIMULATIONS[key]
    if scenario.name in simulation.unsupported:
        return simulation.unsupported[scenario.name]
    if scenario.name == "sources" and not default_provider_registry.require(key).source_field:
        return _NO_SOURCES
    if scenario.name == "revoke" and simulation("probe").sign_in.revoke is None:
        return _NO_REVOCATION
    if scenario.name == "narrows" and not simulation.narrows:
        return _NOT_ASKED_AGAIN
    before_use = scenario.test is test_trouble.test_token_about_to_expire_is_refreshed_first
    if before_use and simulation("probe").sign_in.expires_in is None:
        return _NO_EXPIRY
    return None


def cell(scenario: Scenario, key: str, notes: list[str]) -> str:
    against = reason_against(scenario, key)
    if against is None and (open_gap := gap(scenario.name, key)):
        against = f"not covered: {open_gap}"
    if against is not None:
        if against not in notes:
            notes.append(against)
        return f"no [{notes.index(against) + 1}]"
    if not runs(scenario, key):
        raise ValueError(f"{key} is not in the test of {scenario.title!r}, and gives no reason")
    if scenario.test is test_changes.test_change_arrives:
        return _WHEN[SIMULATIONS[key].arrives[scenario.case]]
    return "yes"


_INTRO = """# Tests of every connector against simulated services

This page is generated. Do not edit it; run `make connector-coverage` after a change.

`make connector-check` runs every registered connector through the real path (sign-in, encrypted
credential, setup, sync engine, ingestion) against a simulated service that is written from the
provider's API documentation. The simulation refuses every address, parameter, header, and paging
token the documentation does not know. No account, key, or network is needed. The normal backend
tests include the suite, so it also runs in CI.

- `yes`: tested, and it must pass. For changes: it arrives with the next sync.
- `yes (second)`: it arrives with the sync after the next one.
- `yes (full)`: the change arrives with the next full pass, because the service or the connector
  does not tell it earlier.
- `no [n]`: does not apply or is not covered, for the reason with that number.

In every test the token must go to the provider's own hosts only, every call must read only and
have a time limit, and no token, name, or text may be in the logs.
"""
_LIMITS = """## What these tests cannot prove

- That a provider really behaves as it documents, today or after its next change.
- That the app you registered at a provider has the right settings: callback address, approved
  scopes, a review by the provider, or an administrator's consent.
- Rights and limits of a real account, plan, or region, and very large amounts of data.
- Speed: time is simulated.

The optional [live check](./LIVE_CHECK.md) answers the first three for one real account.
"""


def render() -> str:
    names = {key: default_provider_registry.require(key).display_name for key in SIMULATIONS}
    keys = sorted(SIMULATIONS, key=lambda key: names[key].lower())
    notes: list[str] = []
    lines = [_INTRO]
    for group, scenarios in GROUPS.items():
        lines += [f"## {group}", "", f"| Scenario | {' | '.join(names[key] for key in keys)} |"]
        lines.append("| --- |" + " --- |" * len(keys))
        for scenario in scenarios:
            cells = " | ".join(cell(scenario, key, notes) for key in keys)
            lines.append(f"| {scenario.title} | {cells} |")
        lines.append("")
    lines += ["## Reasons", ""]
    lines += [f"{number}. {note[0].upper()}{note[1:]}." for number, note in enumerate(notes, 1)]
    lines += ["", _LIMITS, "## Documentation the simulations follow", ""]
    for key in keys:
        simulation = SIMULATIONS[key]("probe")
        pages = dict.fromkeys((*simulation.docs, *simulation.sign_in.docs))
        # An address may be followed by a note, such as the version that was read.
        parts = [page.partition(" ") for page in pages]
        links = ", ".join(f"<{address}> {note}".rstrip() for address, _, note in parts)
        lines.append(f"- {names[key]}: {links}")
    return "\n".join(lines) + "\n"


def write() -> None:
    PATH.write_text(render(), encoding="utf-8")
