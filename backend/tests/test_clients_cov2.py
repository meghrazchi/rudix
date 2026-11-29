"""Coverage round 2: Qdrant, Redis and Neo4j client lifecycle edge paths."""

from __future__ import annotations

import asyncio
import importlib
import sys
from types import SimpleNamespace
from typing import Any

import pytest

from app.clients import neo4j_client, qdrant_bootstrap, redis_client
from app.clients import qdrant_client as qc
from app.core.config import settings

# ---------------------------------------------------------------- Qdrant


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def _log(self, level: str, event: str, **kw: Any) -> None:
        self.events.append((f"{level}:{event}", kw))

    def info(self, event: str, **kw: Any) -> None:
        self._log("info", event, **kw)

    def warning(self, event: str, **kw: Any) -> None:
        self._log("warning", event, **kw)

    def error(self, event: str, **kw: Any) -> None:
        self._log("error", event, **kw)

    def names(self) -> list[str]:
        return [name for name, _ in self.events]


def test_init_qdrant_bootstraps_collection_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = SimpleNamespace(get_collections=lambda: [])
    ensured: list[bool] = []
    monkeypatch.setattr(qc, "create_qdrant_client", lambda _settings: fake)
    monkeypatch.setattr(qc, "ensure_qdrant_collection", lambda: ensured.append(True))
    monkeypatch.setattr(settings, "qdrant_bootstrap_collection", True)
    monkeypatch.setattr(qc, "qdrant_client", None)
    monkeypatch.setattr(qc, "_initialized_client", None)
    qc.init_qdrant()
    assert ensured == [True]
    assert qc.qdrant_client is fake


def test_init_qdrant_skips_bootstrap_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    ensured: list[bool] = []
    monkeypatch.setattr(
        qc, "create_qdrant_client", lambda _s: SimpleNamespace(get_collections=lambda: [])
    )
    monkeypatch.setattr(qc, "ensure_qdrant_collection", lambda: ensured.append(True))
    monkeypatch.setattr(settings, "qdrant_bootstrap_collection", False)
    qc.init_qdrant()
    assert ensured == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, ""), ("Cosine", "cosine"), ("Distance.DOT", "dot")],
)
def test_normalize_distance(value: object, expected: str) -> None:
    assert qc._normalize_distance(value) == expected


def test_qdrant_helpers_require_an_initialised_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qc, "qdrant_client", None)
    for call in (
        qc.ensure_qdrant_payload_indexes,
        lambda: qc.alias_target("alias"),
        qc.ensure_qdrant_collection,
    ):
        with pytest.raises(RuntimeError, match="not initialized"):
            call()


def test_alias_target_without_alias_support_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qc, "qdrant_client", SimpleNamespace())
    assert qc.alias_target("rudix") is None
    monkeypatch.setattr(
        qc,
        "qdrant_client",
        SimpleNamespace(
            get_aliases=lambda: SimpleNamespace(
                aliases=[SimpleNamespace(alias_name="rudix", collection_name="gen_2")]
            )
        ),
    )
    assert qc.alias_target("rudix") == "gen_2"
    assert qc.alias_target("other") is None


async def test_close_async_clients_skips_foreign_loops_and_survives_close_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()
    closed: list[str] = []

    class _Good:
        async def close(self) -> None:
            closed.append("good")

    class _Bad:
        async def close(self) -> None:
            raise RuntimeError("socket gone")

    foreign_loop = asyncio.new_event_loop()
    try:
        registry = {
            ("search", 1): (loop, _Good()),
            ("write", 2): (loop, _Bad()),
            ("search", 3): (foreign_loop, _Good()),
        }
        monkeypatch.setattr(qc, "_async_clients", registry)
        recorder = _Recorder()
        monkeypatch.setattr(qc, "logger", recorder)
        await qc.close_async_qdrant_clients()
        assert closed == ["good"]
        assert list(registry) == [("search", 3)]
        assert recorder.events == [
            ("warning:qdrant.async_client.close_failed", {"error": "RuntimeError"})
        ]
    finally:
        foreign_loop.close()


def test_bootstrap_initialises_client_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(qc, "qdrant_client", None)
    monkeypatch.setattr(qc, "init_qdrant", lambda: calls.append("init"))
    monkeypatch.setattr(qc, "ensure_qdrant_collection", lambda: calls.append("ensure"))
    assert qdrant_bootstrap.bootstrap() is True
    assert calls == ["init", "ensure"]


def test_reconcile_failure_is_reported_as_false(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.vector_index.services import startup

    async def boom() -> str:
        raise RuntimeError("no qdrant")

    monkeypatch.setattr(startup, "reconcile_on_startup", boom)
    recorder = _Recorder()
    monkeypatch.setattr(qdrant_bootstrap, "logger", recorder)
    assert qdrant_bootstrap.reconcile() is False
    assert recorder.events == [("error:vector_index.reconcile.failed", {"error": "RuntimeError"})]
    monkeypatch.setattr(qdrant_bootstrap, "bootstrap", lambda: True)
    monkeypatch.setattr(qdrant_bootstrap, "reconcile", lambda: False)
    assert qdrant_bootstrap.main() == 1


# ---------------------------------------------------------------- Redis


async def test_close_redis_closes_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    class _Client:
        async def aclose(self) -> None:
            closed.append(True)

    monkeypatch.setattr(redis_client, "redis_client", _Client())
    await redis_client.close_redis()
    assert closed == [True]
    monkeypatch.setattr(redis_client, "redis_client", None)
    await redis_client.close_redis()
    assert closed == [True]


# ---------------------------------------------------------------- Neo4j


async def test_init_neo4j_reports_missing_package(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _Recorder()
    monkeypatch.setattr(neo4j_client, "logger", recorder)
    monkeypatch.setattr(neo4j_client, "_NEO4J_PACKAGE_AVAILABLE", False)
    monkeypatch.setattr(neo4j_client, "_neo4j_driver", None)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    await neo4j_client.init_neo4j()
    assert recorder.events == [
        ("error:neo4j.init.failed", {"reason": "neo4j_package_not_installed"})
    ]
    assert neo4j_client.get_driver() is None


async def test_neo4j_close_swallows_driver_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Driver:
        async def close(self) -> None:
            raise RuntimeError("already closed")

    monkeypatch.setattr(neo4j_client, "_neo4j_driver", _Driver())
    await neo4j_client.close_neo4j()
    assert neo4j_client.get_driver() is None


async def test_init_neo4j_closes_a_driver_that_fails_connectivity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Driver:
        async def verify_connectivity(self) -> None:
            raise OSError("unreachable")

        async def close(self) -> None:
            raise RuntimeError("close also fails")

    monkeypatch.setattr(neo4j_client, "_NEO4J_PACKAGE_AVAILABLE", True)
    monkeypatch.setattr(
        neo4j_client,
        "AsyncGraphDatabase",
        SimpleNamespace(driver=lambda *a, **k: _Driver()),
        raising=False,
    )
    monkeypatch.setattr(neo4j_client, "_neo4j_driver", None)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(neo4j_client, "logger", _Recorder())
    await neo4j_client.init_neo4j()
    assert neo4j_client.get_driver() is None


def test_neo4j_package_absence_is_detected_at_import() -> None:
    original = sys.modules.get("neo4j")
    sys.modules["neo4j"] = None  # type: ignore[assignment]
    try:
        importlib.reload(neo4j_client)
        assert neo4j_client._NEO4J_PACKAGE_AVAILABLE is False
    finally:
        if original is not None:
            sys.modules["neo4j"] = original
        else:
            sys.modules.pop("neo4j", None)
        importlib.reload(neo4j_client)
    assert neo4j_client._NEO4J_PACKAGE_AVAILABLE is True
