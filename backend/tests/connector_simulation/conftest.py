"""The world of one test, checked for forbidden requests and leaked text at its end."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from structlog.testing import capture_logs

from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.world import World, open_world


@pytest_asyncio.fixture
async def world(
    sqlite_template_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> AsyncIterator[World]:
    with capture_logs() as events, caplog.at_level(logging.INFO):
        async with open_world(
            sqlite_template_db, tmp_path, monkeypatch, list(SIMULATIONS)
        ) as value:
            yield value
    logged = f"{events}\n{caplog.text}"
    problems = [*value.internet.problems, *leaks(value, logged)]
    assert not problems, "\n".join(dict.fromkeys(problems))


def leaks(world: World, logged: str) -> list[str]:
    """Tokens, people, names, and texts of the simulated accounts that were logged."""
    found = []
    for service in world.internet.peers:
        found += [f"a token of {service.key} was logged" for s in service.secrets() if s in logged]
        if f".{service.name}.example.test" in logged or f"@{service.name}." in logged:
            found.append(f"a person's address of {service.key} was logged")
        if f" {service.name}" in logged:
            found.append(f"a name or text of {service.key} was logged")
    return found
