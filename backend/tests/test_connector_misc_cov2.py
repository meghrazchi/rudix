"""Coverage round 2: small connector modules (crypto, registry, OAuth client, SDK, engine)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.core.config import Environment, settings
from app.domains.connectors.schemas.connectors import ProviderOAuthConfig
from app.domains.connectors.sdk import testing as sdk_testing
from app.domains.connectors.sdk.models import ExternalSource, SyncCursor
from app.domains.connectors.sdk.pagination import paginate_list
from app.domains.connectors.sdk.testing import (
    AdapterContractError,
    FakeProviderAdapter,
    run_adapter_contract_suite,
)
from app.domains.connectors.services import oauth_http_client as oauth_client
from app.domains.connectors.services import platform_observability as po
from app.domains.connectors.services.credential_crypto import (
    CredentialCipher,
    CredentialEncryptionError,
    _derive_fernet_key,
)
from app.domains.connectors.services.oauth_http_client import (
    OAuthLifecycleError,
    _extract_provider_error_code,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    ProviderRegistryError,
)
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine

# --- credential crypto ------------------------------------------------------


def test_cipher_secret_resolution_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CredentialEncryptionError, match="key id is required"):
        CredentialCipher(secret="abc", key_id="   ")
    with pytest.raises(CredentialEncryptionError, match="secret is empty"):
        CredentialCipher(secret="   ")

    monkeypatch.setattr(settings, "connector_credential_encryption_key", SecretStr("from-config"))
    from_config = CredentialCipher(key_id="k1")
    assert from_config.decrypt(from_config.encrypt("hello").ciphertext) == "hello"
    assert from_config.encrypt("x").key_id == "k1"

    monkeypatch.setattr(settings, "connector_credential_encryption_key", None)
    monkeypatch.setattr(settings, "environment", Environment.production)
    with pytest.raises(CredentialEncryptionError, match="required outside development"):
        CredentialCipher(key_id="k1")
    monkeypatch.setattr(settings, "environment", Environment.test)
    assert CredentialCipher(key_id="k1").decrypt(
        CredentialCipher(key_id="k1").encrypt("a").ciphertext
    )

    secret = CredentialCipher(secret=SecretStr("s"), key_id="k")
    with pytest.raises(CredentialEncryptionError, match="could not be decrypted"):
        secret.decrypt("not-a-token")


def test_derive_fernet_key_accepts_valid_fernet_key() -> None:
    from cryptography.fernet import Fernet

    valid = Fernet.generate_key().decode()
    assert _derive_fernet_key(valid) == valid.encode()
    assert _derive_fernet_key("plain secret") != b"plain secret"


# --- provider registry / adapter defaults -----------------------------------


def test_registry_scopes_for_provider_without_oauth() -> None:
    from app.domains.connectors.schemas.connectors import (
        ProviderCapabilities,
        ProviderRegistration,
    )
    from app.models.enums import ConnectorAuthType

    registry = ProviderRegistry()
    registration = ProviderRegistration(
        key="plain",
        display_name="Plain",
        capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.api_token),
        oauth=None,
    )
    registry.register(registration)
    assert registry.validate_scopes("plain", None) == []
    assert registry.validate_scopes("plain", []) == []
    with pytest.raises(ProviderRegistryError, match="does not accept OAuth scopes"):
        registry.validate_scopes("plain", ["read"])


@pytest.mark.anyio
async def test_provider_adapter_default_hooks() -> None:
    class _Adapter(ConnectorProviderAdapter):
        async def list_items(self, **kwargs: Any) -> Any:
            return None

        async def delta_sync(self, **kwargs: Any) -> Any:
            return None

    adapter = _Adapter()
    assert await adapter.fetch_attachments(provider_item_id="1", decrypted_credential={}) == []
    assert (
        await adapter.download_file_content(
            provider_item_id="1", mime_type=None, decrypted_credential={}
        )
        is None
    )


# --- OAuth http client ------------------------------------------------------


def test_extract_provider_error_code_variants() -> None:
    assert _extract_provider_error_code(None) is None
    assert _extract_provider_error_code(httpx.Response(400, text="not json")) is None
    assert _extract_provider_error_code(httpx.Response(400, json=["x"])) is None
    assert _extract_provider_error_code(httpx.Response(400, json={"error": 5})) is None
    assert _extract_provider_error_code(httpx.Response(400, json={"error": "  "})) is None
    assert _extract_provider_error_code(httpx.Response(400, json={"error": " bad "})) == "bad"


class _StatusErrorClient:
    def __init__(self, response: httpx.Response | None) -> None:
        self._response = response

    async def __aenter__(self) -> _StatusErrorClient:
        return self

    async def __aexit__(self, *a: object) -> None:
        return None

    async def post(self, *a: Any, **k: Any) -> Any:
        raise httpx.HTTPStatusError(
            "boom",
            request=httpx.Request("POST", "http://t"),
            response=self._response,  # type: ignore[arg-type]
        )


@pytest.mark.anyio
async def test_post_token_without_response_reports_generic_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(oauth_client.httpx, "AsyncClient", lambda **k: _StatusErrorClient(None))
    client = oauth_client.HttpOAuthTokenClient(client_settings=[], timeout_seconds=1.0)
    with pytest.raises(OAuthLifecycleError, match=r"rejected the request$"):
        await client._post_token(OAUTH, "http://t/token", {"a": "b"})


OAUTH = ProviderOAuthConfig(
    authorization_endpoint="http://t/authorize", token_endpoint="http://t/token"
)


# --- SDK --------------------------------------------------------------------


def test_sdk_models_validation_and_cursor() -> None:
    with pytest.raises(ValueError, match="source_type"):
        ExternalSource(provider_source_id="p", name="n", source_type=" ")
    cursor = SyncCursor(_data={"a": 1})
    with pytest.raises(KeyError, match="missing required key"):
        cursor.require("zzz")
    assert cursor.require("a") == 1
    assert "SyncCursor" in repr(cursor)
    assert cursor.is_json_serializable()
    assert not SyncCursor(_data={"a": object()}).is_json_serializable()
    assert cursor.set("b", 2).to_dict() == {"a": 1, "b": 2}


def test_paginate_list_clamps_negative_offset() -> None:
    page = paginate_list(["a", "b", "c"], cursor={"offset": -5}, page_size=2)
    assert page.items == ["a", "b"] and page.has_more is True
    with pytest.raises(ValueError, match="page_size"):
        paginate_list(["a"], cursor={}, page_size=0)


def _item(**kw: Any) -> Any:
    from app.domains.connectors.sdk.testing import _make_item

    item_type = kw.pop("item_type", None)
    item = _make_item(organization_id=str(uuid4()), **kw)
    if item_type is not None:
        item.item_type = item_type  # assignment skips validation on purpose
    return item


class _BadAdapter(FakeProviderAdapter):
    list_override: Any = None
    delta_override: Any = None

    async def list_items(self, **kwargs: Any) -> Any:
        return self.list_override

    async def delta_sync(self, **kwargs: Any) -> Any:
        return self.delta_override


async def _suite(adapter: Any) -> None:
    await run_adapter_contract_suite(adapter, organization_id="o", connection_id="c")


@pytest.mark.anyio
async def test_contract_suite_detects_violations() -> None:
    from app.models.enums import ExternalItemType

    adapter = _BadAdapter()
    adapter.list_override = "nope"
    with pytest.raises(AdapterContractError, match="must return ItemPage"):
        await _suite(adapter)

    adapter.list_override = ItemPage(items=["bad"], next_cursor=None, has_more=False)  # type: ignore[list-item]
    with pytest.raises(AdapterContractError, match="NormalizedExternalItem"):
        await _suite(adapter)

    adapter.list_override = ItemPage(items=[], next_cursor=None, has_more=True)
    with pytest.raises(AdapterContractError, match="has_more=True"):
        await _suite(adapter)

    adapter.list_override = ItemPage(items=[], next_cursor={"a": 1}, has_more=False)
    with pytest.raises(AdapterContractError, match="has_more=False"):
        await _suite(adapter)

    empty = ItemPage(items=[], next_cursor=None, has_more=False)
    adapter.list_override = empty
    adapter.delta_override = "nope"
    with pytest.raises(AdapterContractError, match="must return DeltaPage"):
        await _suite(adapter)

    adapter.delta_override = DeltaPage(items=["bad"], next_cursor=None, has_more=False)  # type: ignore[list-item]
    with pytest.raises(AdapterContractError, match="must contain DeltaItem"):
        await _suite(adapter)

    adapter.delta_override = DeltaPage(
        items=[DeltaItem(provider_item_id="i1", is_deleted=False, item=None)],
        next_cursor=None,
        has_more=False,
    )
    with pytest.raises(AdapterContractError, match="must have item set"):
        await _suite(adapter)

    comment = _item(item_type=ExternalItemType.comment)
    adapter.delta_override = DeltaPage(
        items=[DeltaItem(provider_item_id="i1", is_deleted=False, item=comment)],
        next_cursor=None,
        has_more=False,
    )
    with pytest.raises(AdapterContractError, match="provider_parent_id"):
        await _suite(adapter)

    good = DeltaPage(
        items=[DeltaItem(provider_item_id="i1", is_deleted=False, item=_item())],
        next_cursor=None,
        has_more=False,
    )
    adapter.delta_override = good
    adapter.list_override = ItemPage(items=[_item()], next_cursor=None, has_more=False)
    await _suite(adapter)


def test_contract_helper_assertions() -> None:
    with pytest.raises(AdapterContractError, match="64-char"):
        sdk_testing._assert_valid_content_hash("ABC")
    with pytest.raises(AdapterContractError, match="JSON-serializable"):
        sdk_testing._assert_json_serializable({"a": object()}, "cursor")


# --- sync engine delegating seams -------------------------------------------


@pytest.mark.anyio
async def test_sync_engine_delegates_to_collaborators() -> None:
    engine = ConnectorSyncEngine()
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def stub(name: str) -> Any:
        async def inner(*a: Any, **k: Any) -> str:
            calls.append((name, a, k))
            return name

        return inner

    engine.planner.get_sync_job = stub("get_sync_job")  # type: ignore[method-assign]
    engine.planner.list_sync_runs = stub("list_sync_runs")  # type: ignore[method-assign]
    engine.planner.require_sync_job = stub("require_sync_job")  # type: ignore[method-assign]
    engine.planner.require_sync_run = stub("require_sync_run")  # type: ignore[method-assign]
    engine.differ.record_conflict = stub("record_conflict")  # type: ignore[method-assign]
    engine.writer.mark_connection_error = stub("mark_connection_error")  # type: ignore[method-assign]
    org, job = uuid4(), uuid4()
    session = object()
    assert await engine.get_sync_job(session, organization_id=org, job_id=job) == "get_sync_job"  # type: ignore[arg-type]
    assert (
        await engine.list_sync_runs(session, organization_id=org, connection_id=job, limit=3)  # type: ignore[arg-type]
        == "list_sync_runs"
    )
    assert calls[-1][2]["limit"] == 3
    assert await engine._require_sync_job(session, org, job) == "require_sync_job"  # type: ignore[arg-type]
    assert await engine._require_sync_run(session, org, job) == "require_sync_run"  # type: ignore[arg-type]
    await engine._record_conflict(
        session,  # type: ignore[arg-type]
        run=object(),  # type: ignore[arg-type]
        external_item=object(),  # type: ignore[arg-type]
        conflict_type="rename",
        detail={"a": 1},
    )
    assert calls[-1][0] == "record_conflict" and calls[-1][2]["conflict_type"] == "rename"
    await engine._mark_connection_error(session, object(), "oops")  # type: ignore[arg-type]
    assert calls[-1][0] == "mark_connection_error"


# --- platform observability: rows whose provider is missing -----------------


class _Rows:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _Rows:
        return self

    def all(self) -> list[Any]:
        return self._items


class _ScriptedSession:
    def __init__(self, results: list[Any]) -> None:
        self._results = results

    async def execute(self, statement: Any) -> Any:
        return self._results.pop(0)


@pytest.mark.anyio
async def test_provider_metrics_skip_rows_without_provider() -> None:
    orphan_connection = SimpleNamespace(provider=None)
    orphan_run = SimpleNamespace(connection=None)
    orphan_run_2 = SimpleNamespace(connection=SimpleNamespace(provider=None))
    session = _ScriptedSession(
        [
            _Rows([orphan_connection]),
            _Rows([orphan_run, orphan_run_2]),
            _Rows([]),
            _Rows([]),
            _Rows([]),
        ]
    )
    now = datetime.now(tz=UTC)
    result = await po.ConnectorPlatformObservabilityService()._load_provider_metrics(
        session,  # type: ignore[arg-type]
        organization_id=uuid4(),
        start_dt=now,
        end_dt=now,
        platform_enabled=True,
    )
    assert result == {}
