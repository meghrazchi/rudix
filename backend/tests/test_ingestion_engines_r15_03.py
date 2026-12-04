"""Per-stage engine switch: python, rust with fallback, and shadow comparison (R15-03)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]

from app.clients import docproc_client, factory
from app.clients.docproc_client import DocprocError, DocprocJob, get_docproc_breaker
from app.clients.docproc_token import DocprocOperation
from app.core.config import settings
from app.workers.ingestion import engines
from app.workers.ingestion.engines import (
    EngineStage,
    Fingerprint,
    RustCall,
    SequenceHasher,
    build_job,
    document_prefix,
    document_version,
    engine_for,
    run_with_engine,
    sequence_hash,
)

ORG = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
OTHER_ORG = "11111111-1111-4111-8111-111111111111"
DOC = UUID("5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c")
PRINT = Fingerprint(counts={"pages": 2}, hashes={"text": "abc"})


@dataclass
class FakeRecorder:
    events: list[dict[str, Any]] = field(default_factory=list)

    async def emit_stage(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


@dataclass
class FakeCtx:
    organization_id: str = ORG
    document_id: UUID = DOC
    recorder: FakeRecorder = field(default_factory=FakeRecorder)
    logs: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)

    def log_stage(self, stage: str, stage_status: str, **fields: Any) -> None:
        self.logs.append((stage, stage_status, fields))


class FakeClient:
    def __init__(self, outcome: Any, calls: list[tuple[DocprocJob, int | None]]) -> None:
        self._outcome = outcome
        self._calls = calls

    async def __aenter__(self) -> FakeClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def run(self, job: DocprocJob, *, max_retries: int | None = None) -> Any:
        self._calls.append((job, max_retries))
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return SimpleNamespace(manifest=self._outcome)


@pytest.fixture
def docproc(monkeypatch: pytest.MonkeyPatch) -> Any:
    state = SimpleNamespace(outcome={"pages": 2}, calls=[], fallbacks=[], shadows=[], rusts=[])
    monkeypatch.setattr(
        factory, "create_docproc_client", lambda _config: FakeClient(state.outcome, state.calls)
    )
    monkeypatch.setattr(
        engines, "record_docproc_fallback", lambda s, r: state.fallbacks.append((s, r))
    )
    monkeypatch.setattr(engines, "record_docproc_rust", lambda s: state.rusts.append(s))
    monkeypatch.setattr(
        engines, "record_docproc_shadow", lambda s, o, d: state.shadows.append((s, o, d))
    )
    return state


def _document(key: str | None = None, version: Any = None) -> Any:
    return SimpleNamespace(
        storage_object_key=key if key is not None else f"uploads/{ORG}/u/{DOC}.pdf",
        current_version_id=version,
    )


def _engine(monkeypatch: pytest.MonkeyPatch, stage: EngineStage, engine: str) -> None:
    monkeypatch.setattr(settings, f"ingest_{stage.value}_engine", engine)


def _call(**kwargs: Any) -> RustCall[str]:
    job = build_job(FakeCtx(), _document(), EngineStage.ocr)  # type: ignore[arg-type]
    assert job is not None
    return RustCall(job=job, **kwargs)


async def _python_value() -> str:
    return "python"


async def _convert(manifest: dict[str, Any]) -> str:
    return f"rust:{manifest['pages']}"


# --- helpers ---------------------------------------------------------------------------


def test_stage_operations_and_engine_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    assert [s.operation for s in EngineStage] == [
        DocprocOperation.ocr,
        DocprocOperation.extract,
        DocprocOperation.chunk,
        DocprocOperation.normalize_scan,
    ]
    assert engine_for(EngineStage.pdf) == "python"
    _engine(monkeypatch, EngineStage.pdf, "shadow")
    assert engine_for(EngineStage.pdf) == "shadow"


def test_fingerprints_compare_counts_and_hashes_only() -> None:
    other = Fingerprint(counts={"pages": 3}, hashes={"text": "abc", "tables": "x"})
    assert PRINT.differing(PRINT) == []
    assert PRINT.differing(other) == ["pages", "tables"]
    assert PRINT.to_record() == {"counts": {"pages": 2}, "hashes": {"text": "abc"}}
    hasher = SequenceHasher()
    for value in ("ab", "c", 1):
        hasher.update(value)
    assert hasher.hexdigest() == sequence_hash(["ab", "c", 1])
    # Length prefixes keep "ab"+"c" apart from "a"+"bc".
    assert sequence_hash(["ab", "c"]) != sequence_hash(["a", "bc"])
    assert len(sequence_hash([])) == 16


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (f"uploads/{ORG}/u/{DOC}.pdf", f"uploads/{ORG}/u/{DOC}"),
        (f"uploads/{ORG}/{DOC}.pdf", f"uploads/{ORG}/{DOC}"),
        (f"uploads/{ORG}/u/{DOC}", f"uploads/{ORG}/u/{DOC}"),
        (f"uploads/{ORG}/u.d/{DOC}", f"uploads/{ORG}/u.d/{DOC}"),
        (f"uploads/{OTHER_ORG}/u/{DOC}.pdf", None),
        (f"connectors/{ORG}/u/{DOC}.pdf", None),
        (f"uploads/{ORG}", None),
        (f"uploads/{ORG}/../{OTHER_ORG}/x.pdf", None),
        (f"uploads/{ORG}//x.pdf", None),
        ("", None),
    ],
)
def test_document_prefix_stays_in_the_organization(key: str, expected: str | None) -> None:
    assert document_prefix(_document(key), ORG) == expected


def test_document_version_is_safe() -> None:
    assert document_version(_document()) == "base"
    version = uuid4()
    assert document_version(_document(version=version)) == str(version)
    assert document_version(_document(version="../../x y")) == "xy"
    assert document_version(_document(version="///")) == "none"


def test_job_is_keyed_by_document_version_stage_and_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx: Any = FakeCtx()
    _engine(monkeypatch, EngineStage.ocr, "rust")
    job = build_job(ctx, _document(), EngineStage.ocr, options={"dpi": 300})
    assert job is not None
    assert job.operation is DocprocOperation.ocr
    assert job.request_id == f"{DOC}.base.ocr.rust"
    assert job.prefix == f"uploads/{ORG}/u/{DOC}"
    assert job.object_key == f"uploads/{ORG}/u/{DOC}.pdf"
    assert job.options == {
        "dpi": 300,
        "result_key": f"uploads/{ORG}/u/{DOC}/docproc/base/ocr-rust.json",
    }
    assert (job.organization_id, job.document_id) == (ORG, str(DOC))
    # A retried stage asks for the same result; another engine gets its own.
    assert build_job(ctx, _document(), EngineStage.ocr, options={"dpi": 300}) == job
    _engine(monkeypatch, EngineStage.ocr, "shadow")
    shadow = build_job(ctx, _document(), EngineStage.ocr)
    assert shadow is not None and shadow.request_id.endswith(".ocr.shadow")
    assert shadow.options["result_key"].endswith("/ocr-shadow.json")


@pytest.mark.isolation
def test_no_job_for_an_object_of_another_organization() -> None:
    ctx: Any = FakeCtx()
    assert build_job(ctx, _document(f"uploads/{OTHER_ORG}/u/{DOC}.pdf"), EngineStage.ocr) is None


# --- python ----------------------------------------------------------------------------


async def test_python_engine_never_builds_a_job(docproc: Any) -> None:
    ctx: Any = FakeCtx()

    def rust() -> RustCall[str]:
        raise AssertionError("must not be called on the python engine")

    result = await run_with_engine(
        ctx, EngineStage.ocr, python=_python_value, rust=rust, fingerprint=lambda _r: PRINT
    )
    assert result == "python"
    assert docproc.calls == [] and ctx.recorder.events == [] and ctx.logs == []


# --- rust ------------------------------------------------------------------------------


async def test_rust_engine_uses_the_converted_manifest(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "rust")
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.ocr,
        python=_python_value,
        rust=lambda: _call(convert=_convert),
        fingerprint=lambda _r: PRINT,
    )
    assert result == "rust:2"
    assert docproc.calls[0][1] is None  # the client's configured retries
    assert docproc.fallbacks == []
    assert docproc.rusts == ["ocr"]  # the denominator of the rollout fallback rate
    event = ctx.recorder.events[0]
    assert event["stage"] == "docproc" and event["stage_status"] == "completed"
    assert event["outputs"] == {"stage": "ocr", "engine": "rust", "outcome": "rust"}
    assert ctx.logs[0][2]["docproc_outcome"] == "rust"


async def _bad_convert(_manifest: dict[str, Any]) -> str:
    raise KeyError("pages")


@pytest.mark.parametrize(
    ("outcome", "rust_kwargs", "has_job", "reason"),
    [
        (DocprocError("not_implemented"), {"convert": _convert}, True, "not_implemented"),
        (DocprocError("unavailable"), {"convert": _convert}, True, "unavailable"),
        (DocprocError("circuit_open"), {"convert": _convert}, True, "circuit_open"),
        ({"pages": 1}, {}, True, "unsupported"),
        ({"pages": 1}, {"convert": _bad_convert}, True, "bad_manifest"),
        ({"pages": 1}, {}, False, "unsupported"),
    ],
)
async def test_rust_engine_falls_back_to_python(
    docproc: Any,
    monkeypatch: pytest.MonkeyPatch,
    outcome: Any,
    rust_kwargs: dict[str, Any],
    has_job: bool,
    reason: str,
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "rust")
    docproc.outcome = outcome
    ctx: Any = FakeCtx()
    python_runs: list[int] = []

    async def python() -> str:
        python_runs.append(1)
        return "python"

    result = await run_with_engine(
        ctx,
        EngineStage.ocr,
        python=python,
        rust=lambda: _call(**rust_kwargs) if has_job else None,
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python" and python_runs == [1]
    assert docproc.fallbacks == [("ocr", reason)]
    assert docproc.rusts == []  # a fallback never counts as a rust success
    assert ctx.recorder.events[0]["outputs"] == {
        "stage": "ocr",
        "engine": "rust",
        "outcome": "fallback",
        "reason": reason,
    }
    assert len(docproc.calls) == (1 if has_job else 0)


async def test_python_errors_propagate_after_a_fallback(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.clean, "rust")
    ctx: Any = FakeCtx()

    async def python() -> str:
        raise ValueError("python failed")

    with pytest.raises(ValueError, match="python failed"):
        await run_with_engine(
            ctx, EngineStage.clean, python=python, rust=lambda: None, fingerprint=lambda _r: PRINT
        )
    assert docproc.fallbacks == [("clean", "unsupported")]


# --- shadow ----------------------------------------------------------------------------


def _shadow_print(manifest: dict[str, Any]) -> Fingerprint:
    return Fingerprint(counts={"pages": manifest["pages"]}, hashes={"text": "abc"})


def _broken_print(_manifest: dict[str, Any]) -> Fingerprint:
    raise ValueError("bad")


def _routed_print(_manifest: dict[str, Any]) -> Fingerprint:
    raise DocprocError("rotated_page")


async def test_shadow_match_keeps_python_and_records_fingerprints(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.chunk,
        python=_python_value,
        rust=lambda: _call(convert=_convert, fingerprint=_shadow_print),
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert docproc.calls[0][1] == 0  # shadow calls never retry
    assert docproc.shadows == [("chunk", "match", [])]
    outputs = ctx.recorder.events[0]["outputs"]
    assert outputs["outcome"] == "match" and outputs["differing"] == []
    assert outputs["python"] == outputs["rust"] == PRINT.to_record()


async def test_shadow_mismatch_names_fields_never_text(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    docproc.outcome = {"pages": 5, "text": "secret document text"}
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.chunk,
        python=_python_value,
        rust=lambda: _call(fingerprint=_shadow_print),
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert docproc.shadows == [("chunk", "mismatch", ["pages"])]
    outputs = ctx.recorder.events[0]["outputs"]
    assert outputs["rust"]["counts"] == {"pages": 5}
    assert "secret document text" not in repr(ctx.recorder.events) + repr(ctx.logs)


@pytest.mark.parametrize(
    ("outcome", "rust_kwargs", "has_job", "expected"),
    [
        (DocprocError("timeout"), {"fingerprint": _shadow_print}, True, "timeout"),
        ({"pages": 2}, {}, True, "unsupported"),
        ({"pages": 2}, {"fingerprint": _broken_print}, True, "bad_manifest"),
        ({"pages": 2}, {"fingerprint": _routed_print}, True, "rotated_page"),
        ({"pages": 2}, {}, False, "unsupported"),
        (RuntimeError("unexpected"), {"fingerprint": _shadow_print}, True, "internal"),
    ],
)
async def test_shadow_failures_never_affect_the_python_result(
    docproc: Any,
    monkeypatch: pytest.MonkeyPatch,
    outcome: Any,
    rust_kwargs: dict[str, Any],
    has_job: bool,
    expected: str,
) -> None:
    _engine(monkeypatch, EngineStage.pdf, "shadow")
    docproc.outcome = outcome
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.pdf,
        python=_python_value,
        rust=lambda: _call(**rust_kwargs) if has_job else None,
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert docproc.shadows == [("pdf", expected, [])]
    assert docproc.fallbacks == []
    assert ctx.recorder.events[0]["outputs"] == {
        "stage": "pdf",
        "engine": "shadow",
        "outcome": expected,
    }


async def test_shadow_compare_failure_is_recorded(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "shadow")
    ctx: Any = FakeCtx()

    def broken(_result: str) -> Fingerprint:
        raise TypeError("cannot fingerprint")

    result = await run_with_engine(
        ctx,
        EngineStage.ocr,
        python=_python_value,
        rust=lambda: _call(fingerprint=_shadow_print),
        fingerprint=broken,
    )
    assert result == "python"
    assert docproc.shadows == [("ocr", "compare_failed", [])]


async def test_shadow_cancels_docproc_when_python_fails(
    monkeypatch: pytest.MonkeyPatch, docproc: Any
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "shadow")
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def slow_call(_job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return {}  # pragma: no cover - cancelled above

    monkeypatch.setattr(engines, "_call", slow_call)

    async def python() -> str:
        await started.wait()
        raise ValueError("python failed")

    ctx: Any = FakeCtx()
    with pytest.raises(ValueError, match="python failed"):
        await run_with_engine(
            ctx,
            EngineStage.ocr,
            python=python,
            rust=lambda: _call(fingerprint=_shadow_print),
            fingerprint=lambda _r: PRINT,
        )
    assert cancelled == [True]
    assert docproc.shadows == [] and ctx.recorder.events == []


async def test_default_call_goes_through_the_factory_client(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = _call().job
    assert await engines._call(job, max_retries=1) == {"pages": 2}
    assert docproc.calls == [(job, 1)]


# --- unexpected errors, time limits, and slow shadow calls ------------------------------


def _broken_builder() -> RustCall[str]:
    raise RuntimeError("job builder bug")


@pytest.mark.parametrize("source", ["builder", "client"])
async def test_rust_engine_falls_back_on_unexpected_errors(
    docproc: Any, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "rust")
    # An httpx error outside httpx.HTTPError escapes the client's own mapping.
    docproc.outcome = httpx.InvalidURL("bad url")
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.ocr,
        python=_python_value,
        rust=_broken_builder if source == "builder" else lambda: _call(convert=_convert),
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert docproc.fallbacks == [("ocr", "internal")]
    assert docproc.rusts == []
    assert ctx.recorder.events[0]["outputs"]["reason"] == "internal"


async def _time_limited_convert(_manifest: dict[str, Any]) -> str:
    raise SoftTimeLimitExceeded()


@pytest.mark.parametrize("where", ["client", "convert"])
async def test_rust_engine_never_swallows_a_task_time_limit(
    docproc: Any, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "rust")
    if where == "client":
        docproc.outcome = SoftTimeLimitExceeded()
    python_runs: list[int] = []

    async def python() -> str:
        python_runs.append(1)
        return "python"

    with pytest.raises(SoftTimeLimitExceeded):
        await run_with_engine(
            FakeCtx(),  # type: ignore[arg-type]
            EngineStage.ocr,
            python=python,
            rust=lambda: _call(convert=_time_limited_convert),
            fingerprint=lambda _r: PRINT,
        )
    assert python_runs == [] and docproc.fallbacks == []


async def test_shadow_job_builder_errors_never_reach_the_python_path(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.pdf, "shadow")
    ctx: Any = FakeCtx()
    result = await run_with_engine(
        ctx,
        EngineStage.pdf,
        python=_python_value,
        rust=_broken_builder,
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert docproc.shadows == [("pdf", "internal", [])]
    assert docproc.calls == []


async def test_a_slow_shadow_call_is_cancelled_after_the_shadow_wait(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    monkeypatch.setattr(settings, "docproc_shadow_wait_seconds", 0.05)
    cancelled: list[bool] = []

    async def slow_call(_job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return {}  # pragma: no cover - cancelled above

    monkeypatch.setattr(engines, "_call", slow_call)
    monkeypatch.setattr(docproc_client, "_breaker", None)
    monkeypatch.setattr(settings, "docproc_breaker_failure_threshold", 1)
    ctx: Any = FakeCtx()
    loop = asyncio.get_running_loop()
    started = loop.time()
    result = await run_with_engine(
        ctx,
        EngineStage.chunk,
        python=_python_value,
        rust=lambda: _call(fingerprint=_shadow_print),
        fingerprint=lambda _r: PRINT,
    )
    assert result == "python"
    assert loop.time() - started < 5
    assert cancelled == [True]
    assert docproc.shadows == [("chunk", "timeout", [])]
    assert ctx.recorder.events[0]["outputs"]["outcome"] == "timeout"
    # The cancelled call never reached the client's accounting; it counts as a failure here.
    breaker = get_docproc_breaker(
        threshold=settings.docproc_breaker_failure_threshold,
        reset_seconds=settings.docproc_breaker_reset_seconds,
    )
    assert breaker.failures == 1 and breaker.is_open


# --- shadow mode never swallows a time limit or a cancellation of the stage -------------


def _time_limited_print(_value: Any) -> Fingerprint:
    raise SoftTimeLimitExceeded()


@pytest.mark.parametrize("where", ["python_fingerprint", "rust_fingerprint", "client"])
async def test_shadow_engine_never_swallows_a_task_time_limit(
    docproc: Any, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    _engine(monkeypatch, EngineStage.ocr, "shadow")
    if where == "client":
        docproc.outcome = SoftTimeLimitExceeded()
    rust_print = _time_limited_print if where == "rust_fingerprint" else _shadow_print
    python_print = _time_limited_print if where == "python_fingerprint" else lambda _r: PRINT
    ctx: Any = FakeCtx()
    with pytest.raises(SoftTimeLimitExceeded):
        await run_with_engine(
            ctx,
            EngineStage.ocr,
            python=_python_value,
            rust=lambda: _call(fingerprint=rust_print),
            fingerprint=python_print,
        )
    assert docproc.shadows == [] and ctx.recorder.events == []


@pytest.mark.parametrize(
    ("error", "propagates"), [(RuntimeError("late"), False), (SoftTimeLimitExceeded(), True)]
)
async def test_a_shadow_call_that_ends_badly_after_cancellation(
    docproc: Any, monkeypatch: pytest.MonkeyPatch, error: BaseException, propagates: bool
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    monkeypatch.setattr(settings, "docproc_shadow_wait_seconds", 0.01)
    monkeypatch.setattr(docproc_client, "_breaker", None)

    async def slow_call(_job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            raise error from None
        return {}  # pragma: no cover - cancelled above

    monkeypatch.setattr(engines, "_call", slow_call)
    ctx: Any = FakeCtx()
    run = run_with_engine(
        ctx,
        EngineStage.chunk,
        python=_python_value,
        rust=lambda: _call(fingerprint=_shadow_print),
        fingerprint=lambda _r: PRINT,
    )
    if propagates:
        with pytest.raises(SoftTimeLimitExceeded):
            await run
        assert docproc.shadows == []
    else:
        assert await run == "python"
        assert docproc.shadows == [("chunk", "timeout", [])]


async def test_cancelling_the_stage_while_it_drains_the_shadow_call(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    monkeypatch.setattr(settings, "docproc_shadow_wait_seconds", 0.01)
    monkeypatch.setattr(docproc_client, "_breaker", None)
    draining = asyncio.Event()

    async def stubborn_call(_job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            draining.set()
            await asyncio.sleep(30)  # cancelled again when the stage itself is cancelled
        return {}  # pragma: no cover - cancelled above

    monkeypatch.setattr(engines, "_call", stubborn_call)
    ctx: Any = FakeCtx()
    stage = asyncio.create_task(
        run_with_engine(
            ctx,
            EngineStage.chunk,
            python=_python_value,
            rust=lambda: _call(fingerprint=_shadow_print),
            fingerprint=lambda _r: PRINT,
        )
    )
    await asyncio.wait_for(draining.wait(), timeout=5)
    stage.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(stage, timeout=5)
    assert docproc.shadows == [] and ctx.recorder.events == []


async def test_cancelling_the_stage_while_it_waits_for_the_shadow_call(
    docproc: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _engine(monkeypatch, EngineStage.chunk, "shadow")
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def slow_call(_job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return {}  # pragma: no cover - cancelled above

    monkeypatch.setattr(engines, "_call", slow_call)
    ctx: Any = FakeCtx()
    # Python returns without suspending, so the stage already waits for the shadow call
    # once that call has started.
    stage = asyncio.create_task(
        run_with_engine(
            ctx,
            EngineStage.chunk,
            python=_python_value,
            rust=lambda: _call(fingerprint=_shadow_print),
            fingerprint=lambda _r: PRINT,
        )
    )
    await asyncio.wait_for(started.wait(), timeout=5)
    stage.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(stage, timeout=5)
    assert cancelled == [True]
    assert docproc.shadows == [] and ctx.recorder.events == []
