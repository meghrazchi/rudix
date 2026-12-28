"""Every connector package: setup asks for little, and customers never share memory."""

from __future__ import annotations

import sys
from types import ModuleType
from typing import Any

import pytest

from app.domains.connectors.provider_discovery import discover_provider_modules
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services import sync_engine
from app.domains.connectors.services.provider_adapter import SourcePage
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.models.enums import ConnectorAuthType
from tests.connector_contract import module_state, setup_problems, shared_state

PLUGINS = {module.PROVIDER_KEY: module.ADAPTER for module in discover_provider_modules("plugin")}
# Importing the engine registers the adapters; the older ones have no plugin module.
ADAPTERS = dict(sync_engine.default_sync_adapter_registry._adapters)


def test_every_plugin_is_registered() -> None:
    assert ADAPTERS and set(PLUGINS) <= set(ADAPTERS)


@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_connector_shares_nothing_between_customers(key: str) -> None:
    assert shared_state(ADAPTERS[key]) == []
    package = type(ADAPTERS[key]).__module__.rsplit(".", 1)[0]
    modules = [module for name, module in sys.modules.items() if name.startswith(f"{package}.")]
    assert modules
    assert [found for module in modules for found in module_state(module)] == []


@pytest.mark.parametrize("key", sorted(ADAPTERS))
def test_connector_setup_asks_for_little(key: str) -> None:
    assert setup_problems(default_provider_registry.require(key), ADAPTERS[key]) == []


class _Listing(FakeProviderAdapter):
    async def discover_sources(self, **_: Any) -> SourcePage:
        return SourcePage()


def _registration(properties: dict[str, Any], **kwargs: Any) -> ProviderRegistration:
    required = kwargs.pop("required", [])
    return ProviderRegistration(
        key="demo",
        display_name="Demo",
        capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
        config_schema={"type": "object", "properties": properties, "required": required},
        oauth=ProviderOAuthConfig(
            authorization_endpoint="https://{site}.example.test/a",
            token_endpoint="https://{site}.example.test/t",
            endpoint_params={"site": "[a-z]+"},
        ),
        **kwargs,
    )


def test_setup_rules_accept_address_list_and_defaults() -> None:
    good = _registration(
        {
            "site": {"type": "string", "title": "Address"},
            "rooms": {"type": "array", "title": "Rooms"},
            "months": {"type": "integer", "title": "Months", "default": 12},
        },
        required=["site", "rooms"],
        source_field="rooms",
    )
    assert setup_problems(good, _Listing()) == []
    assert setup_problems(good, FakeProviderAdapter()) == [
        "source_field is set but the adapter lists no sources"
    ]
    bad = _registration({"token": {"type": "string"}}, required=["token"])
    assert setup_problems(bad, FakeProviderAdapter()) == [
        "token is required but cannot be chosen from a list",
        "token has no title",
        "token has no default",
        "something is missing that setup does not ask for",
    ]
    with pytest.raises(ValueError, match="source_field"):
        _registration({}, source_field="rooms")


class _Holder:
    def __init__(self, **values: Any) -> None:
        self.__dict__.update(values)


def test_shared_state_is_found_and_scoped_memory_is_allowed() -> None:
    clean = _Holder(memory=ScopedMemory(), limit=5, inner=_Holder(names=("a", "b")), make=dict)
    assert shared_state(clean) == []
    leaky = _Holder(texts={}, inner=_Holder(seen=[]))
    assert shared_state(leaky) == ["adapter.texts", "adapter.inner.seen"]
    module = ModuleType("demo")
    module.CACHE = {}  # type: ignore[attr-defined]
    module.LABELS = {"a": 1}  # type: ignore[attr-defined]
    assert module_state(module) == ["demo.CACHE"]


def test_scoped_memory_keeps_connections_apart() -> None:
    now = [0.0]
    memory: ScopedMemory[str] = ScopedMemory(max_entries=2, ttl_seconds=10, clock=lambda: now[0])
    # Two organizations signed in to the same workspace: same token, different connections.
    ours = {"access_token": "same", "connection_scope": "org-a:1"}
    theirs = {"access_token": "same", "connection_scope": "org-b:2"}
    memory.put(ours, "page", "our text")
    assert memory.get(theirs, "page") is None
    assert memory.pop(theirs, "page") is None
    assert memory.get(ours, "page") == "our text"
    assert memory.pop(ours, "page") == "our text"
    assert memory.get(ours, "page") is None
    memory.put(ours, "old", "x")
    now[0] = 10
    assert memory.get(ours, "old") is None
    for key in ("a", "b", "c"):
        memory.put(ours, key, key)
    assert [memory.get(ours, key) for key in ("a", "b", "c")] == [None, "b", "c"]
    for credential in ({"access_token": "same"}, {"connection_scope": ""}):
        with pytest.raises(ValueError, match="which connection"):
            memory.get(credential, "page")
