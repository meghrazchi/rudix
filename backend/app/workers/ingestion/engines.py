"""Per-stage engine switch between the Python path and docproc (R15-03).

``INGEST_OCR_ENGINE``, ``INGEST_PDF_ENGINE``, ``INGEST_CHUNK_ENGINE``, and
``INGEST_CLEAN_ENGINE`` each take:

- ``python`` (default): the in-process path only, exactly as before 1.5.0.
- ``rust``: docproc first; any failure, timeout, open circuit, or result this build cannot
  use runs the Python path for that stage and counts
  ``rudix_docproc_fallback_total{stage,reason}``.
- ``shadow``: Python is the source of truth; docproc runs at the same time (no retries) and
  only its fingerprint (counts and hashes, never text) is compared with Python's. Once
  Python is done the call gets at most ``DOCPROC_SHADOW_WAIT_SECONDS`` more (then
  ``timeout``). The outcome goes to ``rudix_docproc_shadow_total`` and the pipeline run record (node
  ``docproc``).

A docproc job is keyed by document, version, stage, and engine: its ``request_id`` and the
``result_key`` option are derived from those four, so a retried stage or a redelivered task
asks for the same result object instead of creating another one.

OCR runs on docproc from R15-04 (``app/workers/ingestion/docproc_ocr.py`` reads the result
object and the manifest fingerprint), PDF extraction from R15-05
(``app/workers/ingestion/docproc_extract.py``). A PDF the service routes back (a table it is
not sure about, a rotated or too complex page, the page limit) falls back with the route
reason (``table_low_confidence`` and so on). Cleaning (with language detection and DLP) and
chunking run on docproc from R15-06 (``app/workers/ingestion/docproc_text.py``): their
input lives in stage artifacts (PostgreSQL), so the job's ``prepare`` step first stages the
pages as ``<prefix>/docproc/<version>/<stage>-<engine>-input.json`` (written again on a
retry, removed with the document's other objects); a page text that cannot be encoded
falls back with reason ``unsupported``, a failed write with ``stage_input_failed``. A
chunking strategy the service does not run (``hierarchical``, ``adaptive_hybrid``) falls
back with ``unsupported`` without a call.

A ``rust`` result is used in two steps: ``convert`` checks and parses the manifest (any
failure falls back, before anything is written), then ``commit`` writes it (its errors
propagate as the Python path's do; a fallback would write the pages twice).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.clients import factory
from app.clients.docproc_client import DocprocError, DocprocJob, get_docproc_breaker
from app.clients.docproc_token import DocprocOperation
from app.core.config import settings
from app.core.metrics_docproc import (
    record_docproc_fallback,
    record_docproc_permanent,
    record_docproc_rust,
    record_docproc_shadow,
)
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.offload import run_cpu
from app.workers.time_limits import time_limit_error_code

RECORD_NODE = "docproc"
_UNSAFE_ID_CHARS = re.compile(r"[^A-Za-z0-9-]")


class EngineStage(StrEnum):
    ocr = "ocr"
    pdf = "pdf"
    chunk = "chunk"
    clean = "clean"

    @property
    def operation(self) -> DocprocOperation:
        return _OPERATIONS[self]


_OPERATIONS: dict[EngineStage, DocprocOperation] = {
    EngineStage.ocr: DocprocOperation.ocr,
    EngineStage.pdf: DocprocOperation.extract,
    EngineStage.chunk: DocprocOperation.chunk,
    EngineStage.clean: DocprocOperation.normalize_scan,
}


def engine_for(stage: EngineStage) -> str:
    """The configured engine of ``stage``: ``python``, ``rust``, or ``shadow``."""
    return str(getattr(settings, f"ingest_{stage.value}_engine"))


@dataclass(frozen=True)
class Fingerprint:
    """Counts and hashes of a stage result; never text."""

    counts: dict[str, int] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)

    def differing(self, other: Fingerprint) -> list[str]:
        names = set(self.counts) | set(other.counts) | set(self.hashes) | set(other.hashes)
        return sorted(
            name
            for name in names
            if self.counts.get(name) != other.counts.get(name)
            or self.hashes.get(name) != other.hashes.get(name)
        )

    def to_record(self) -> dict[str, Any]:
        return {"counts": dict(self.counts), "hashes": dict(self.hashes)}


class SequenceHasher:
    """Incremental form of ``sequence_hash`` for results that stream (extract pages)."""

    def __init__(self) -> None:
        self._digest = hashlib.sha256()

    def update(self, value: str | int) -> None:
        raw = str(value).encode("utf-8")
        self._digest.update(len(raw).to_bytes(8, "big"))
        self._digest.update(raw)

    def hexdigest(self) -> str:
        return self._digest.hexdigest()[:16]


def sequence_hash(values: Iterable[str | int]) -> str:
    """SHA-256 (first 16 hex characters) of the values, each length-prefixed."""
    hasher = SequenceHasher()
    for value in values:
        hasher.update(value)
    return hasher.hexdigest()


@dataclass(frozen=True)
class RustCall[T]:
    """One docproc job plus what this build can do with its manifest.

    ``convert`` turns a manifest into the stage result (``rust`` mode) without side effects;
    a ``DocprocError`` it raises falls back with that reason, anything else with
    ``bad_manifest``. ``commit`` then writes the result (optional; its errors propagate).
    ``fingerprint`` reads a manifest's fingerprint without side effects (``shadow`` mode).
    ``permanent`` turns a docproc error into the stage's own permanent error instead of a
    fallback (an encrypted PDF). Each is ``None`` until the operation's package defines the
    manifest (OCR: R15-04; PDF: R15-05; the text stages: R15-06). ``prepare`` runs before
    the call in ``rust`` and ``shadow`` mode (the text stages stage their input with it); a
    ``DocprocError`` it raises falls back with that reason, anything else with ``internal``.
    """

    job: DocprocJob
    convert: Callable[[dict[str, Any]], Awaitable[T]] | None = None
    fingerprint: Callable[[dict[str, Any]], Fingerprint] | None = None
    commit: Callable[[T], Awaitable[T]] | None = None
    permanent: Callable[[DocprocError], Exception | None] | None = None
    prepare: Callable[[], Awaitable[None]] | None = None


def _safe_id(value: object) -> str:
    return _UNSAFE_ID_CHARS.sub("", str(value))[:40] or "none"


def document_version(document: Any) -> str:
    """The version part of the job key: the current F253 version row, else ``base``."""
    version = getattr(document, "current_version_id", None)
    return _safe_id(version) if version is not None else "base"


def document_prefix(document: Any, organization_id: str) -> str | None:
    """``uploads/<org>/<user>/<document>`` of the stored object, or None when the key is
    not under this organization's upload folder (never sent to docproc)."""
    key = str(getattr(document, "storage_object_key", "") or "").strip()
    parts = key.split("/")
    if len(parts) < 3 or parts[0] != "uploads" or parts[1] != str(organization_id):
        return None
    if any(part in {"", ".", ".."} for part in parts):
        return None
    stem, dot, suffix = key.rpartition(".")
    if dot and suffix and "/" not in suffix and "/" in stem:
        return stem
    return key


def build_job(
    ctx: StageContext,
    document: Any,
    stage: EngineStage,
    *,
    options: Mapping[str, Any] | None = None,
    staged_input: bool = False,
) -> DocprocJob | None:
    """The docproc job for the document's stored object, keyed by document, version, stage,
    and engine; None when the object is outside the organization's upload folder.

    With ``staged_input`` the job reads ``<prefix>/docproc/<version>/<stage>-<engine>-
    input.json`` (written by the stage's ``prepare`` step) instead of the upload."""
    prefix = document_prefix(document, ctx.organization_id)
    if prefix is None:
        return None
    engine = engine_for(stage)
    version = document_version(document)
    request_id = f"{_safe_id(ctx.document_id)}.{version}.{stage.value}.{engine}"
    job_options = dict(options or {})
    base = f"{prefix}/docproc/{version}/{stage.value}-{engine}"
    job_options["result_key"] = f"{base}.json"
    object_key = f"{base}-input.json" if staged_input else str(document.storage_object_key).strip()
    return DocprocJob(
        operation=stage.operation,
        organization_id=str(ctx.organization_id),
        document_id=str(ctx.document_id),
        object_key=object_key,
        prefix=prefix,
        request_id=request_id,
        options=job_options,
    )


async def _call(job: DocprocJob, *, max_retries: int | None) -> dict[str, Any]:
    async with factory.create_docproc_client(settings) as client:
        response = await client.run(job, max_retries=max_retries)
    return response.manifest


async def _record(ctx: StageContext, stage: EngineStage, outputs: dict[str, Any]) -> None:
    payload = {"stage": stage.value, "engine": engine_for(stage), **outputs}
    ctx.log_stage(RECORD_NODE, "completed", **{f"docproc_{k}": v for k, v in payload.items()})
    await ctx.recorder.emit_stage(stage=RECORD_NODE, stage_status="completed", outputs=payload)


async def _fallback[T](
    ctx: StageContext, stage: EngineStage, reason: str, python: Callable[[], Awaitable[T]]
) -> T:
    record_docproc_fallback(stage.value, reason)
    await _record(ctx, stage, {"outcome": "fallback", "reason": reason})
    return await python()


def _reraise_time_limit(exc: BaseException) -> None:
    """Celery's time-limit exceptions are ``Exception`` subclasses; they must end the task,
    never turn into a fallback that keeps working past the limit."""
    if time_limit_error_code(exc) is not None:
        raise exc


async def _run_rust[T](
    ctx: StageContext,
    stage: EngineStage,
    python: Callable[[], Awaitable[T]],
    build: Callable[[], RustCall[T] | None],
) -> T:
    # Only the docproc side is guarded: the fallbacks run outside the ``try`` so an error of
    # the Python path propagates unchanged and Python never runs twice.
    rust: RustCall[T] | None = None
    try:
        rust = build()
        if rust is not None and rust.prepare is not None:
            await rust.prepare()
        manifest = await _call(rust.job, max_retries=None) if rust is not None else None
    except DocprocError as error:
        permanent = rust.permanent(error) if rust and rust.permanent else None
        if permanent is not None:
            record_docproc_permanent(stage.value, error.reason)
            await _record(ctx, stage, {"outcome": "failed", "reason": error.reason})
            raise permanent from None
        return await _fallback(ctx, stage, error.reason, python)
    except Exception as exc:
        # Anything else from the job builder or the client path (an httpx error outside
        # ``httpx.HTTPError``, a bug) still runs the Python path instead of failing.
        _reraise_time_limit(exc)
        return await _fallback(ctx, stage, "internal", python)
    if rust is None or manifest is None:
        return await _fallback(ctx, stage, "unsupported", python)
    if rust.convert is None:
        return await _fallback(ctx, stage, "unsupported", python)
    try:
        result = await rust.convert(manifest)
    except DocprocError as error:
        return await _fallback(ctx, stage, error.reason, python)
    except Exception as exc:
        _reraise_time_limit(exc)
        return await _fallback(ctx, stage, "bad_manifest", python)
    if rust.commit is not None:
        result = await rust.commit(result)
    record_docproc_rust(stage.value)
    await _record(ctx, stage, {"outcome": "rust"})
    return result


async def _shadow_fingerprint(build: Callable[[], RustCall[Any] | None]) -> Fingerprint:
    rust = build()
    if rust is None:
        raise DocprocError("unsupported")
    if rust.prepare is not None:
        await rust.prepare()
    manifest = await _call(rust.job, max_retries=0)
    if rust.fingerprint is None:
        raise DocprocError("unsupported")
    try:
        return rust.fingerprint(manifest)
    except DocprocError:
        # A reason the manifest itself carries (a routed document) is recorded as is.
        raise
    except Exception as exc:
        _reraise_time_limit(exc)
        raise DocprocError("bad_manifest") from exc


async def _cancel_shadow(task: asyncio.Task[Fingerprint]) -> None:
    """Cancel the shadow task and wait for it to end.

    Only the shadow task's own ending is absorbed: its ``CancelledError`` or error. A
    cancellation aimed at the stage itself (``run_async`` cancels the stage after a time
    limit signal) and a task time limit propagate."""
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        if (current := asyncio.current_task()) is not None and current.cancelling():
            raise
    except Exception as exc:
        _reraise_time_limit(exc)


def _count_shadow_timeout() -> None:
    """A shadow call cancelled after the shadow wait never reaches the client's own failure
    accounting, so it counts here; a hanging service then opens the circuit."""
    get_docproc_breaker(
        threshold=settings.docproc_breaker_failure_threshold,
        reset_seconds=settings.docproc_breaker_reset_seconds,
    ).record_failure()


async def _await_shadow(task: asyncio.Task[Fingerprint]) -> Fingerprint:
    """The shadow result, waiting at most ``DOCPROC_SHADOW_WAIT_SECONDS`` after Python is
    done; a slower call is cancelled, counted by the circuit breaker, and recorded as
    ``timeout``."""
    try:
        done, _pending = await asyncio.wait({task}, timeout=settings.docproc_shadow_wait_seconds)
    except BaseException:
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        raise
    if not done:
        await _cancel_shadow(task)
        _count_shadow_timeout()
        raise DocprocError("timeout")
    return task.result()


async def _run_shadow[T](
    ctx: StageContext,
    stage: EngineStage,
    python: Callable[[], Awaitable[T]],
    build: Callable[[], RustCall[T] | None],
    fingerprint: Callable[[T], Fingerprint],
) -> T:
    # The job is built inside the task, so a failing builder never reaches the Python path.
    task = asyncio.create_task(_shadow_fingerprint(build))
    try:
        result = await python()
    except BaseException:
        task.cancel()
        with contextlib.suppress(BaseException):
            await task
        raise
    outputs: dict[str, Any]
    try:
        rust_print = await _await_shadow(task)
    except DocprocError as error:
        outputs = {"outcome": error.reason}
    except Exception as exc:
        _reraise_time_limit(exc)
        outputs = {"outcome": "internal"}
    else:
        try:
            # A Python fingerprint may hash or scan the whole text; keep it off the loop.
            python_print = await run_cpu(fingerprint, result)
            differing = python_print.differing(rust_print)
            outputs = {
                "outcome": "mismatch" if differing else "match",
                "differing": differing,
                "python": python_print.to_record(),
                "rust": rust_print.to_record(),
            }
        except Exception as exc:
            _reraise_time_limit(exc)
            outputs = {"outcome": "compare_failed"}
    record_docproc_shadow(stage.value, outputs["outcome"], outputs.get("differing", []))
    await _record(ctx, stage, outputs)
    return result


async def run_with_engine[T](
    ctx: StageContext,
    stage: EngineStage,
    *,
    python: Callable[[], Awaitable[T]],
    rust: Callable[[], RustCall[T] | None],
    fingerprint: Callable[[T], Fingerprint],
) -> T:
    """Run one stage's CPU work on the configured engine (see the module docstring).

    ``python`` must build its work when called (not before), so a fallback runs it once;
    ``rust`` builds the docproc job and is never called on the ``python`` engine.
    Exceptions of the Python path propagate unchanged in every mode.
    """
    engine = engine_for(stage)
    if engine == "rust":
        return await _run_rust(ctx, stage, python, rust)
    if engine == "shadow":
        return await _run_shadow(ctx, stage, python, rust, fingerprint)
    return await python()
