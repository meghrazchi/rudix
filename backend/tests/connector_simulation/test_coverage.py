"""Every connector has a simulation, every simulation is complete, and the table is current."""

from __future__ import annotations

import pytest

from tests.connector_simulation import coverage
from tests.connector_simulation import test_changes as changes
from tests.connector_simulation import test_check as check
from tests.connector_simulation import test_customers as customers
from tests.connector_simulation import test_trouble as trouble
from tests.connector_simulation.registry import PROVIDER_KEYS, SIMULATIONS
from tests.connector_simulation.service import CHANGES


def test_every_connector_has_a_simulation() -> None:
    missing = sorted(set(PROVIDER_KEYS) - set(SIMULATIONS))
    assert not missing, f"write tests/connector_simulation/providers/<name>.py for {missing}"
    assert set(SIMULATIONS) == set(PROVIDER_KEYS)


@pytest.mark.parametrize("key", sorted(SIMULATIONS))
def test_simulation_says_what_it_leaves_out(key: str) -> None:
    simulation = SIMULATIONS[key]
    assert simulation.docs and simulation("probe").sign_in.docs
    for change in CHANGES:
        assert (change in simulation.arrives) != (change in simulation.unsupported), change


def test_every_scenario_is_in_the_table() -> None:
    listed = {scenario.test for group in coverage.GROUPS.values() for scenario in group}
    for module in (changes, check, customers, trouble):
        tests = {value for name, value in vars(module).items() if name.startswith("test_")}
        assert tests <= listed, {test.__name__ for test in tests - listed}


def test_the_table_is_current() -> None:
    stored = coverage.PATH.read_text(encoding="utf-8") if coverage.PATH.exists() else ""
    assert stored == coverage.render(), "run `make connector-coverage`"


def test_a_scenario_without_a_test_needs_a_reason() -> None:
    scenario = coverage.Scenario("Moon phase", changes.test_change_arrives, "moon", "moon")
    with pytest.raises(ValueError, match="gives no reason"):
        coverage.cell(scenario, "box", [])
