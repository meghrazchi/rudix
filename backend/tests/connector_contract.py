"""Rules every connector package must follow: simple setup and separate customers.

Used by ``test_connector_registry_contract.py`` for all registered connectors; a connector's own
tests can call the same functions.
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorProviderAdapter
from app.domains.connectors.services.setup_schema import missing_settings, setup_fields

_PLAIN = (str, bytes, int, float, bool, type(None), frozenset, type, ModuleType, ScopedMemory)
_MUTABLE = (dict, list, set, bytearray)


def setup_problems(registration: ProviderRegistration, adapter: Any) -> list[str]:
    """Only a sign-in address and one list to choose from may be asked; the rest has defaults."""
    problems = []
    lists_sources = type(adapter).discover_sources is not ConnectorProviderAdapter.discover_sources
    if registration.source_field is not None and not lists_sources:
        problems.append("source_field is set but the adapter lists no sources")
    for field in setup_fields(registration):
        if field.required and field.step == "advanced":
            problems.append(f"{field.name} is required but cannot be chosen from a list")
        if not field.definition.get("title"):
            problems.append(f"{field.name} has no title")
        if field.step == "advanced" and "default" not in field.definition:
            problems.append(f"{field.name} has no default")
    asked = [field.name for field in setup_fields(registration) if field.step != "advanced"]
    if not set(missing_settings(registration, {})) <= set(asked):
        problems.append("something is missing that setup does not ask for")
    return problems


def shared_state(value: Any, path: str = "adapter", depth: int = 0) -> list[str]:
    """Places where an adapter could keep one customer's data for another one."""
    if isinstance(value, _MUTABLE):
        return [path]
    if isinstance(value, _PLAIN) or callable(value) or depth > 4:
        return []
    if isinstance(value, tuple):
        inner = {str(index): entry for index, entry in enumerate(value)}
    else:
        inner = dict(getattr(value, "__dict__", {}))
        for slot in getattr(type(value), "__slots__", ()):
            if hasattr(value, slot):
                inner[slot] = getattr(value, slot)
    return [
        found
        for name, entry in inner.items()
        for found in shared_state(entry, f"{path}.{name}", depth + 1)
    ]


def module_state(module: ModuleType) -> list[str]:
    """Empty module-level containers: they exist to be filled, for everybody."""
    return [
        f"{module.__name__}.{name}"
        for name, value in vars(module).items()
        if isinstance(value, _MUTABLE) and not value and not name.startswith("__")
    ]
