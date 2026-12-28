"""Logs name an item by its id in Rudix: ids of a source may hold paths and names."""

from __future__ import annotations

import sys
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.core.logging import get_logger
from app.domains.connectors.services.ingestion_bridge import ConnectorIngestionBridge
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import Service
from tests.connector_simulation.wire import Fault, fault_reply
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


def _fresh_loggers(monkeypatch: pytest.MonkeyPatch) -> None:
    """A logger keeps the setup of its first use. When another test has set logging up again
    since then, ``capture_logs`` would miss its lines."""
    for name, module in list(sys.modules.items()):
        if name.startswith("app.domains.connectors.") and hasattr(module, "_logger"):
            monkeypatch.setattr(module, "_logger", get_logger(name))


async def test_no_path_in_the_logs(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub files through every end an item can have: stored, refused, failed, not stored."""
    service: Service = SIMULATIONS["github"]("alpha")
    service.add_odd()  # one file without text, one that is no text
    tenant = await world.connect(service)
    ingest = ConnectorIngestionBridge.ingest_item

    async def ingest_or_fail(self: ConnectorIngestionBridge, session: Any, **item: Any) -> Any:
        if item["title"].endswith("Old.md"):
            raise ValueError(f"cannot store {item['title']}")
        return await ingest(self, session, **item)

    monkeypatch.setattr(ConnectorIngestionBridge, "ingest_item", ingest_or_fail)
    _fresh_loggers(monkeypatch)
    world.internet.faults = [
        Fault(fault_reply("500"), lambda call: call.path.endswith("README.md"))
    ]
    with capture_logs() as events:
        await world.sync_ok(tenant)
        service.new()
        service.move()
        await world.sync_ok(tenant)
    names = {event["event"] for event in events}
    assert {
        "connector.ingestion.result",
        "connector.ingestion.download_failed",
        "connector.ingestion.bridge_error",
    } <= names
    logged = str(events)
    paths = ("README", "Guide", "Old.md", "New rules", "logo.png", "Broken", "Huge", "Empty")
    assert not [part for part in (*paths, "Handbook", "handbook", "docs/") if part in logged]
    results = [event for event in events if event["event"] == "connector.ingestion.result"]
    assert all(event["external_item_id"] for event in results)
