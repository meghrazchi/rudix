"""Finds self-contained connector packages, so adding one changes no shared file.

A package ``providers/<name>/`` takes part when it has both:

- ``registration.py`` with ``REGISTRATION``: a ``ProviderRegistration`` (metadata only);
- ``plugin.py`` with ``PROVIDER_KEY`` (the registration's key) and ``ADAPTER``, a
  ``ConnectorProviderAdapter`` instance.

This module lives outside ``providers`` because importing that package loads every adapter.
"""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from types import ModuleType

_PACKAGE = "app.domains.connectors.providers"
_DIRECTORY = Path(__file__).with_name("providers")


def discover_provider_modules(name: str) -> list[ModuleType]:
    """The ``<name>`` module of every provider package that has one, in a stable order."""
    return [
        import_module(f"{_PACKAGE}.{path.parent.name}.{name}")
        for path in sorted(_DIRECTORY.glob(f"*/{name}.py"))
    ]
