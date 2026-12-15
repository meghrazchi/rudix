"""Unit tests of the export's bridge, progress, findings, passphrase and graph helpers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.domains.portability.services.export import bridge as bridge_module
from app.domains.portability.services.export.bridge import BridgeClosed, LoopBridge
from app.domains.portability.services.export.findings import Findings, StrictExportError
from app.domains.portability.services.export.graph import graph_driver, graph_value
from app.domains.portability.services.export.passphrase import (
    PassphraseEnvelopeError,
    open_passphrase,
    seal_passphrase,
)
from app.domains.portability.services.export.progress import (
    ExportCancelled,
    Progress,
    ProgressTracker,
)
from tests.portability_export_support import MemorySink

# ----------------------------------------------------------------------------- bridge


async def test_bridge_iterate_and_close_variants() -> None:
    loop = asyncio.get_running_loop()
    bridge = LoopBridge(loop)
    closed: list[bool] = []

    async def gen() -> AsyncIterator[int]:
        try:
            yield 1
            yield 2
        finally:
            closed.append(True)

    class Plain:
        """An async iterator without ``aclose``."""

        def __init__(self) -> None:
            self.left = [7]

        def __aiter__(self) -> Plain:
            return self

        async def __anext__(self) -> int:
            if not self.left:
                raise StopAsyncIteration
            return self.left.pop()

    def work() -> tuple[list[int], list[int], list[int]]:
        full = list(bridge.iterate(gen()))
        partial = []
        for item in bridge.iterate(gen()):
            partial.append(item)
            break
        return full, partial, list(bridge.iterate(Plain()))

    assert await asyncio.to_thread(work) == ([1, 2], [1], [7])
    assert closed == [True, True]
    assert await asyncio.to_thread(bridge.run, asyncio.sleep(0, "x")) == "x"


# --------------------------------------------------------------------------- progress


async def test_tracker_counts_flushes_and_cancels() -> None:
    sink = MemorySink()
    tracker = ProgressTracker(sink, flush_every=2)
    await tracker.stage("objects", note="x")
    await tracker.batch(rows=2, nbytes=10, objects=1)  # pending 1: only the cancel check
    assert len(sink.published) == 1
    await tracker.batch(rows=1)  # pending 2: flush
    assert len(sink.published) == 2
    state = sink.published[-1][1]
    assert (state["rows"], state["bytes"], state["objects"], state["note"]) == (3, 10, 1, "x")
    stopper = ProgressTracker(MemorySink(cancel_after=0), flush_every=5)
    with pytest.raises(ExportCancelled):
        await stopper.batch(rows=1)
    flusher = ProgressTracker(MemorySink(cancel_after=0), flush_every=1)
    with pytest.raises(ExportCancelled):
        await flusher.flush()
    assert Progress().as_json()["rows"] == 0


def test_findings_enforce() -> None:
    findings = Findings()
    findings.note("fine")
    findings.enforce(True)
    findings.problem("bad")
    findings.enforce(False)
    with pytest.raises(StrictExportError):
        findings.enforce(True)
    assert findings.warnings == ["fine", "bad"]


# ------------------------------------------------------------------------- passphrase


def test_passphrase_envelope() -> None:
    envelope = seal_passphrase("a long enough phrase", now=1000.0)
    assert "a long enough phrase" not in envelope
    assert open_passphrase(envelope, now=1100.0) == "a long enough phrase"
    with pytest.raises(PassphraseEnvelopeError):
        open_passphrase(envelope, now=1000.0 + 7200)
    assert open_passphrase(envelope, ttl_seconds=10_000, now=1000.0 + 7200)
    for bad in ("", "garbage", envelope[:-4] + "AAAA"):
        with pytest.raises(PassphraseEnvelopeError):
            open_passphrase(bad)
    from app.shared.crypto.credential_cipher import CredentialCipher

    wrong_shape = CredentialCipher().encrypt('{"x": 1}').ciphertext
    with pytest.raises(PassphraseEnvelopeError):
        open_passphrase(wrong_shape)


# -------------------------------------------------------------------------------- graph


def test_graph_driver_follows_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients import neo4j_client
    from app.core.config import settings

    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert graph_driver() is None
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(neo4j_client, "get_driver", lambda: "driver")
    assert graph_driver() == "driver"


def test_graph_value_conversions() -> None:
    class Spatial:
        def __str__(self) -> str:
            return "POINT(1 2)"

    value = graph_value({"a": [1, (2, None)], "b": True, "c": 1.5, "d": "s", "e": Spatial()})
    assert value == {"a": [1, [2, None]], "b": True, "c": 1.5, "d": "s", "e": "POINT(1 2)"}


# ------------------------------------------------------------- bridge guards (review fixes)


async def test_bridge_refuses_calls_after_close() -> None:
    bridge = LoopBridge(asyncio.get_running_loop())
    bridge.close()

    def work() -> None:
        bridge.run(asyncio.sleep(0))

    with pytest.raises(BridgeClosed):
        await asyncio.to_thread(work)


async def test_bridge_refuses_a_closed_loop() -> None:
    loop = asyncio.new_event_loop()
    loop.close()
    bridge = LoopBridge(loop)
    with pytest.raises(BridgeClosed):
        bridge.run(asyncio.sleep(0))


async def test_bridge_wraps_a_loop_that_rejects_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(_coro: Any, _loop: Any) -> Any:
        raise RuntimeError("closed meanwhile")

    monkeypatch.setattr(bridge_module.asyncio, "run_coroutine_threadsafe", refuse)
    with pytest.raises(BridgeClosed):
        LoopBridge(asyncio.get_running_loop()).run(asyncio.sleep(0))


async def test_bridge_times_out_instead_of_blocking_forever() -> None:
    bridge = LoopBridge(asyncio.get_running_loop(), timeout=0.05)

    async def never() -> None:
        await asyncio.Event().wait()

    with pytest.raises(BridgeClosed):
        await asyncio.to_thread(bridge.run, never())


async def test_bridge_stops_a_pending_call_when_closed() -> None:
    bridge = LoopBridge(asyncio.get_running_loop(), timeout=30)

    async def never() -> None:
        await asyncio.Event().wait()

    task = asyncio.create_task(asyncio.to_thread(bridge.run, never()))
    await asyncio.sleep(0.1)
    bridge.close()
    with pytest.raises(BridgeClosed):
        await asyncio.wait_for(task, 5)


async def test_bridge_reports_a_cancelled_call() -> None:
    bridge = LoopBridge(asyncio.get_running_loop())

    async def cancelled() -> None:
        raise asyncio.CancelledError

    with pytest.raises(BridgeClosed):
        await asyncio.to_thread(bridge.run, cancelled())


async def test_cancelled_build_closes_the_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.portability.services.export import runner
    from app.domains.portability.services.export.options import ExportOptions

    seen: list[Any] = []

    async def cancelled(_fn: Any, bridge: Any, *_args: Any) -> None:
        seen.append(bridge)
        raise asyncio.CancelledError

    monkeypatch.setattr(runner.asyncio, "to_thread", cancelled)
    options = ExportOptions(include_vectors=False, include_graph=False)
    with pytest.raises(asyncio.CancelledError):
        await runner.build_archive(None, "p", None, options, None, None)  # type: ignore[arg-type]
    with pytest.raises(BridgeClosed):
        seen[0].run(asyncio.sleep(0))
