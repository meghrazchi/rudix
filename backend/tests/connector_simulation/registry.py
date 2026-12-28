"""Finds the simulation of every connector."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path

from app.domains.connectors import providers as _load_adapters  # noqa: F401
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_simulation.service import Service

SIMULATIONS: dict[str, type[Service]] = {
    module.SIMULATION.key: module.SIMULATION
    for path in sorted(Path(__file__).with_name("providers").glob("[a-z]*.py"))
    for module in [import_module(f"tests.connector_simulation.providers.{path.stem}")]
}
PROVIDER_KEYS = [registration.key for registration in default_provider_registry.list()]
