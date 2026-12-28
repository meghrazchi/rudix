"""The world of one test, checked for forbidden requests and leaked text at its end."""

from __future__ import annotations

import logging
import os
from collections import Counter
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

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
    # Records are kept per phase. ``httpx`` logs every address; production turns that off
    # (``configure_logging``).
    records = [
        record.getMessage()
        for phase in ("setup", "call", "teardown")
        for record in caplog.get_records(phase)
        if record.name != "httpx"
    ]
    logged = "\n".join([str(events), *records])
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
        if any(item_id in logged for item_id in service.expected if "/" in item_id):
            found.append(f"an item id of {service.key} that holds a path was logged")
    return found


def pytest_terminal_summary(terminalreporter: Any) -> None:
    """One line per connector, for ``make connector-check``."""
    if not os.environ.get("CONNECTOR_CHECK_SUMMARY"):
        return
    counts = {key: Counter[str]() for key in sorted(SIMULATIONS)}
    failed: dict[str, list[str]] = {}
    for outcome in ("passed", "failed", "error", "skipped"):
        for report in terminalreporter.stats.get(outcome, []):
            name = report.nodeid.rsplit("::", 1)[-1]
            for key in counts:
                if f"[{key}]" in name or f"[{key}-" in name:
                    counts[key]["failed" if outcome == "error" else outcome] += 1
                    if outcome in ("failed", "error"):
                        failed.setdefault(key, []).append(name)
    terminalreporter.section("connectors")
    for key, count in counts.items():
        state = "FAILED" if count["failed"] else "ok" if count["passed"] else "not run"
        terminalreporter.write_line(
            f"{state:8} {key:32} {count['passed']:3} passed, {count['failed']} failed, "
            f"{count['skipped']} do not apply"
        )
        for name in dict.fromkeys(failed.get(key, [])):
            terminalreporter.write_line(f"           {name}")
