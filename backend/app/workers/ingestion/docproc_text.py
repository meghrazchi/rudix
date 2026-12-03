"""docproc text stages (R15-06): staged inputs, ``/v1/normalize-scan`` and ``/v1/chunk``
manifests, shadow fingerprints, and the ``rust`` results.

Cleaning and chunking read their pages from stage artifacts (PostgreSQL), which the service
cannot read, so ``stage_input`` writes them as one JSON object below the document's
``docproc/`` folder first (``{"version": 1, "pages": [{"page_number", "text"}]}``). The
service writes its result, text included, to the ``result_key`` the worker asked for and
returns a manifest without text. ``rust`` mode reads the result, checks its size and
SHA-256 against the manifest, and rebuilds what the Python path returns: the cleaned
sections and ``TextCleaningStats`` plus the language and DLP counts of the same pass, or the
``ChunkPayload`` list. Anything unexpected raises ``ValueError``, which the engine switch
records as ``bad_manifest``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Any, cast
from uuid import UUID

from app.clients.docproc_client import DocprocError
from app.domains.documents.chunking.protocol import ChunkPayload
from app.domains.documents.chunking.strategies._base import resolve_encoding
from app.domains.documents.services.dlp_service import DlpFinding
from app.domains.documents.services.language_detection_service import (
    LanguageDetectionResult,
)
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import TextCleaningStats
from app.workers.ingestion.engines import Fingerprint
from app.workers.ingestion.offload import run_cpu
from app.workers.ingestion.storage import _read_object_bytes, _write_object_bytes
from app.workers.time_limits import time_limit_error_code

INPUT_VERSION = 1
MANIFEST_VERSION = 1
STRATEGY_VERSION = "1.0"
# The strategies the service runs; ``hierarchical`` and ``adaptive_hybrid`` stay in Python.
CHUNK_STRATEGIES = frozenset(
    {
        "token_recursive",
        "token_fixed",
        "paragraph_recursive",
        "sentence_window",
        "page_aware",
        "heading_aware",
    }
)
_LANGUAGES = frozenset({"en", "de", "es", "fr"})
_STAT_NAMES = tuple(item.name for item in fields(TextCleaningStats))

ObjectReader = Callable[..., bytes]
ObjectWriter = Callable[..., None]


@dataclass
class CleanOutcome:
    """The clean stage's result. The docproc engine also carries the language and the DLP
    counts it computed over the same cleaned text (the Python path computes them later)."""

    sections: list[ExtractedSection]
    stats: TextCleaningStats
    language: LanguageDetectionResult | None = None
    dlp_findings: list[DlpFinding] | None = None
    dlp_skipped: bool = False


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("unexpected docproc text manifest")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return _is_int(value) or isinstance(value, float)


def _dict(value: object) -> dict[str, Any]:
    _check(isinstance(value, dict))
    return cast(dict[str, Any], value)


def _list(value: object) -> list[Any]:
    _check(isinstance(value, list))
    return cast(list[Any], value)


# --- staged input ---------------------------------------------------------------------


def encode_input(pages: Iterable[tuple[int, str]]) -> bytes:
    """The staged input object. Text that is not valid Unicode (a lone surrogate) cannot be
    written as UTF-8: ``DocprocError("unsupported")``, so the stage stays on Python."""
    payload = {
        "version": INPUT_VERSION,
        "pages": [{"page_number": number, "text": text} for number, text in pages],
    }
    try:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError as exc:
        raise DocprocError("unsupported") from exc


async def stage_input(
    pages: list[tuple[int, str]],
    *,
    bucket: str,
    object_key: str,
    write: ObjectWriter = _write_object_bytes,
) -> None:
    """Writes the pages where the job reads them (overwritten on a retry, so a redelivered
    task stages the same bytes and the service can reuse its stored result)."""
    data = await run_cpu(encode_input, pages)
    try:
        await run_cpu(
            write, bucket=bucket, object_key=object_key, data=data, content_type="application/json"
        )
    except Exception as exc:
        if time_limit_error_code(exc) is not None:
            raise
        raise DocprocError("stage_input_failed") from exc


def _checked_result(
    raw: bytes, manifest: Mapping[str, Any], kind: str, result_key: str
) -> dict[str, Any]:
    _check(manifest.get("kind") == kind and manifest.get("version") == MANIFEST_VERSION)
    _check(manifest.get("result_key") == result_key)
    _check(len(raw) == manifest.get("result_bytes"))
    _check(hashlib.sha256(raw).hexdigest() == manifest.get("result_sha256"))
    document = _dict(json.loads(raw))
    _check(document.get("version") == MANIFEST_VERSION)
    return document


def _fingerprint(
    manifest: Mapping[str, Any], kind: str, counts: tuple[str, ...], hashes: tuple[str, ...]
) -> Fingerprint:
    _check(manifest.get("kind") == kind and manifest.get("version") == MANIFEST_VERSION)
    fingerprint = _dict(manifest.get("fingerprint"))
    raw_counts = _dict(fingerprint.get("counts"))
    raw_hashes = _dict(fingerprint.get("hashes"))
    _check(all(_is_int(raw_counts.get(name)) for name in counts))
    _check(all(isinstance(raw_hashes.get(name), str) for name in hashes))
    return Fingerprint(
        counts={name: int(raw_counts[name]) for name in counts},
        hashes={name: str(raw_hashes[name]) for name in hashes},
    )


# --- normalize-scan -------------------------------------------------------------------

SCAN_COUNTS = ("pages", "chars", "dlp_findings")
SCAN_HASHES = ("page_numbers", "text", "stats", "language", "dlp")


def scan_manifest_fingerprint(manifest: Mapping[str, Any]) -> Fingerprint:
    """The fingerprint docproc computed with ``clean_fingerprint``'s rules (no text)."""
    return _fingerprint(manifest, "normalize-scan", SCAN_COUNTS, SCAN_HASHES)


def _language(value: object) -> LanguageDetectionResult:
    language = _dict(value)
    code, confidence = language.get("code"), language.get("confidence")
    _check((code is None or code in _LANGUAGES) and _is_number(confidence))
    return LanguageDetectionResult(language_code=code, confidence=float(cast(float, confidence)))


def _findings(value: object) -> tuple[list[DlpFinding], bool]:
    dlp = _dict(value)
    findings = []
    for raw in _list(dlp.get("findings")):
        item = _dict(raw)
        category, count = item.get("category"), item.get("count")
        _check(isinstance(category, str) and _is_int(count) and int(cast(int, count)) > 0)
        findings.append(DlpFinding(category=str(category), count=int(cast(int, count))))
    skipped = dlp.get("skipped")
    _check(isinstance(skipped, bool))
    _check(dlp.get("total_findings") == sum(f.count for f in findings))
    return findings, bool(skipped)


def parse_scan_result(
    raw: bytes, manifest: Mapping[str, Any], *, result_key: str, page_numbers: list[int]
) -> CleanOutcome:
    """The stored scan as the clean stage's result, after checking it is the object the
    manifest describes and covers the staged pages in order."""
    document = _checked_result(raw, manifest, "normalize-scan", result_key)
    sections = []
    for item in _list(document.get("pages")):
        page = _dict(item)
        number, text, chars = page.get("page_number"), page.get("text"), page.get("char_count")
        _check(_is_int(number) and isinstance(text, str) and chars == len(cast(str, text)))
        sections.append(
            ExtractedSection(
                page_number=int(cast(int, number)), text=str(text), char_count=len(str(text))
            )
        )
    _check([s.page_number for s in sections] == page_numbers)
    stats_raw = _dict(document.get("stats"))
    _check(set(stats_raw) == set(_STAT_NAMES) and all(map(_is_int, stats_raw.values())))
    findings, skipped = _findings(document.get("dlp"))
    return CleanOutcome(
        sections=sections,
        stats=TextCleaningStats(**{name: int(stats_raw[name]) for name in _STAT_NAMES}),
        language=_language(document.get("language")),
        dlp_findings=findings,
        dlp_skipped=skipped,
    )


async def convert_scan_manifest(
    manifest: Mapping[str, Any],
    *,
    bucket: str,
    result_key: str,
    page_numbers: list[int],
    read: ObjectReader = _read_object_bytes,
) -> CleanOutcome:
    """Reads the result object the manifest points at and converts it (``rust`` mode). The
    manifest must name the ``result_key`` this worker asked for."""
    _check(manifest.get("result_key") == result_key)
    raw = await run_cpu(read, bucket=bucket, object_key=result_key)
    return await run_cpu(
        parse_scan_result, raw, manifest, result_key=result_key, page_numbers=page_numbers
    )


# --- chunk ----------------------------------------------------------------------------

CHUNK_COUNTS = ("chunks", "tokens")
CHUNK_HASHES = ("text", "token_counts", "page_numbers")


@dataclass(frozen=True)
class ChunkJobSpec:
    """What the chunk job needs from the stage's ``ChunkingService``."""

    strategy: str
    chunk_size_tokens: int
    chunk_overlap_tokens: int
    min_tokens: int
    embedding_model: str
    index_version: str
    encoding: str

    def options(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "chunk_size_tokens": self.chunk_size_tokens,
            "chunk_overlap_tokens": self.chunk_overlap_tokens,
            "min_tokens": self.min_tokens,
            "encoding": self.encoding,
        }


def chunk_job_spec(service: Any) -> ChunkJobSpec | None:
    """The resolved settings of a ``ChunkingService`` whose strategy docproc runs; None for
    any other service or strategy (the stage stays on Python)."""
    profile = getattr(service, "_profile", None)
    strategy = getattr(profile, "strategy", None)
    size = getattr(profile, "chunk_size_tokens", None)
    overlap = getattr(profile, "chunk_overlap_tokens", None)
    min_tokens = getattr(profile, "min_tokens", None)
    model = getattr(service, "embedding_model", None)
    index_version = getattr(service, "index_version", None)
    if strategy not in CHUNK_STRATEGIES or not all(map(_is_int, (size, overlap, min_tokens))):
        return None
    if not isinstance(model, str) or not isinstance(index_version, str):
        return None
    return ChunkJobSpec(
        strategy=str(strategy),
        chunk_size_tokens=int(cast(int, size)),
        chunk_overlap_tokens=int(cast(int, overlap)),
        min_tokens=int(cast(int, min_tokens)),
        embedding_model=model,
        index_version=index_version,
        encoding=resolve_encoding(model).name,
    )


def chunk_manifest_fingerprint(manifest: Mapping[str, Any]) -> Fingerprint:
    """The fingerprint docproc computed with ``chunk_fingerprint``'s rules (no text)."""
    return _fingerprint(manifest, "chunk", CHUNK_COUNTS, CHUNK_HASHES)


def _optional_str(value: object) -> str | None:
    _check(value is None or isinstance(value, str))
    return cast(str | None, value)


def parse_chunk_result(
    raw: bytes,
    manifest: Mapping[str, Any],
    *,
    result_key: str,
    spec: ChunkJobSpec,
    document_id: UUID,
) -> list[ChunkPayload]:
    """The stored chunks as the ``ChunkPayload`` list the Python strategy returns."""
    document = _checked_result(raw, manifest, "chunk", result_key)
    _check(document.get("strategy") == spec.strategy)
    _check(document.get("strategy_version") == STRATEGY_VERSION)
    _check(document.get("encoding") == spec.encoding)
    chunks: list[ChunkPayload] = []
    for index, item in enumerate(_list(document.get("chunks"))):
        chunk = _dict(item)
        page, text, tokens = chunk.get("page_number"), chunk.get("text"), chunk.get("token_count")
        _check(chunk.get("chunk_index") == index and (page is None or _is_int(page)))
        _check(
            isinstance(text, str) and bool(text) and _is_int(tokens) and int(cast(int, tokens)) > 0
        )
        chunks.append(
            ChunkPayload(
                document_id=document_id,
                page_number=None if page is None else int(cast(int, page)),
                chunk_index=index,
                text=str(text),
                token_count=int(cast(int, tokens)),
                embedding_model=spec.embedding_model,
                index_version=spec.index_version,
                strategy_name=spec.strategy,
                strategy_version=STRATEGY_VERSION,
                section_path=_optional_str(chunk.get("section_path")),
                block_type=_optional_str(chunk.get("block_type")),
            )
        )
    _check(manifest.get("chunk_count") == len(chunks))
    return chunks


async def convert_chunk_manifest(
    manifest: Mapping[str, Any],
    *,
    bucket: str,
    result_key: str,
    spec: ChunkJobSpec,
    document_id: UUID,
    read: ObjectReader = _read_object_bytes,
) -> list[ChunkPayload]:
    """Reads the result object the manifest points at and converts it (``rust`` mode)."""
    _check(manifest.get("result_key") == result_key)
    raw = await run_cpu(read, bucket=bucket, object_key=result_key)
    return await run_cpu(
        parse_chunk_result,
        raw,
        manifest,
        result_key=result_key,
        spec=spec,
        document_id=document_id,
    )
