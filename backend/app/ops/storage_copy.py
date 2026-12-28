"""Verified copy of the application bucket between two S3 stores (ADR 0002).

Used to move an installation from MinIO to SeaweedFS, and back for a rollback
(``scripts/storage_copy.py``, docs/runbooks/MINIO_TO_SEAWEEDFS.md).

- The source is only listed and read. Nothing is ever written or deleted there.
- Every object is downloaded once, hashed (SHA-256), uploaded with its content type and
  metadata, and read back from the target; only an equal hash counts as copied.
- The target object remembers the source ETag and the hash in its metadata, so a second run
  skips what is already there: an interrupted run continues where it stopped.
- ``check`` reads both sides completely and compares hashes, without writing.

Object keys can hold file names, so they are never logged: failures carry the key in the
result, and the command writes them to a file only its owner can read.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, Literal

from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from app.core.logging import get_logger
from app.ops.backup.objects import SourceObject, list_source_objects

logger = get_logger("ops.storage_copy")

Mode = Literal["dry_run", "copy", "check"]
Outcome = Literal["copied", "to_copy", "unchanged", "verified", "failed"]

META_ETAG: Final[str] = "rudix-copy-etag"
META_SHA256: Final[str] = "rudix-copy-sha256"
CHUNK_BYTES: Final[int] = 1024 * 1024
_MISSING_CODES: Final[frozenset[str]] = frozenset({"404", "NoSuchKey", "NotFound"})
_CHANGED_CODES: Final[frozenset[str]] = _MISSING_CODES | {"412", "PreconditionFailed"}
# Headers of the source object that travel with it.
_COPIED_HEADERS: Final[tuple[str, ...]] = (
    "ContentType",
    "ContentEncoding",
    "ContentDisposition",
    "ContentLanguage",
    "CacheControl",
)


class StorageCopyError(RuntimeError):
    """The copy refused to run; the message is safe to print."""


@dataclass(frozen=True, slots=True)
class Failure:
    key: str
    reason: str


@dataclass(slots=True)
class CopyResult:
    mode: Mode
    source_objects: int = 0
    source_bytes: int = 0
    copied: int = 0
    copied_bytes: int = 0
    to_copy: int = 0
    unchanged: int = 0
    verified: int = 0
    # Objects of the target that the source does not have. ``stale`` are the ones an earlier
    # run copied: they were deleted at the source since.
    target_only: int = 0
    stale: int = 0
    stale_removed: int = 0
    failures: list[Failure] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures

    def summary(self) -> dict[str, Any]:
        """Counts only: no key, address, or credential."""
        reasons: dict[str, int] = {}
        for failure in self.failures:
            reasons[failure.reason] = reasons.get(failure.reason, 0) + 1
        counts = (
            "source_objects",
            "source_bytes",
            "copied",
            "copied_bytes",
            "to_copy",
            "unchanged",
            "verified",
            "target_only",
            "stale",
            "stale_removed",
        )
        return {
            "mode": self.mode,
            "ok": self.ok,
            **{name: getattr(self, name) for name in counts},
            "failed": len(self.failures),
            "failure_reasons": reasons,
        }


def unsafe_key(key: str) -> bool:
    """Keys SeaweedFS would store under another name (or refuse): empty or dot segments.

    Rudix never creates such keys; copying one could overwrite another object.
    """
    segments = key.removesuffix("/").split("/")
    return any(segment in ("", ".", "..") for segment in segments)


def _code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _head(client: Any, bucket: str, key: str) -> dict[str, Any] | None:
    try:
        head: dict[str, Any] = client.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if _code(exc) in _MISSING_CODES:
            return None
        raise
    return head


def _read(body: Any, sink: IO[bytes] | None = None) -> tuple[str, int]:
    """SHA-256 and length of a response body, one chunk in memory at a time."""
    digest = hashlib.sha256()
    size = 0
    try:
        while chunk := body.read(CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
            if sink is not None:
                sink.write(chunk)
    finally:
        body.close()
    return digest.hexdigest(), size


class StorageCopy:
    """One run over one bucket pair."""

    def __init__(
        self,
        *,
        source: Any,
        source_bucket: str,
        target: Any,
        target_bucket: str,
        work_dir: Path | None = None,
        workers: int = 4,
        progress: Callable[[int], None] | None = None,
    ) -> None:
        self.source = source
        self.source_bucket = source_bucket
        self.target = target
        self.target_bucket = target_bucket
        self.work_dir = work_dir
        self.workers = workers
        self.progress = progress

    def run(self, mode: Mode, *, remove_stale: bool = False) -> CopyResult:
        result = CopyResult(mode=mode)
        handle = {"dry_run": self._plan, "copy": self._copy, "check": self._check}[mode]
        source_keys: set[str] = set()

        def items() -> Iterator[SourceObject]:
            for item in list_source_objects(self.source, self.source_bucket):
                source_keys.add(item.key)
                result.source_objects += 1
                result.source_bytes += item.size
                yield item

        for done, (item, outcome, reason) in enumerate(self._each(items(), handle), start=1):
            self._record(result, item, outcome, reason)
            if self.progress is not None:
                self.progress(done)
        self._compare_target(result, source_keys, remove=remove_stale and mode == "copy")
        logger.info("storage_copy.finished", **result.summary())
        return result

    def _each(
        self,
        items: Iterable[SourceObject],
        handle: Callable[[SourceObject], tuple[Outcome, str]],
    ) -> Iterator[tuple[SourceObject, Outcome, str]]:
        """Run ``handle`` in threads; at most a few items wait, whatever the bucket size."""

        def guarded(item: SourceObject) -> tuple[SourceObject, Outcome, str]:
            if unsafe_key(item.key):
                return item, "failed", "unsupported_key"
            try:
                return item, *handle(item)
            except ClientError as exc:
                # The object changed or went away between the listing and the read.
                changed = _code(exc) in _CHANGED_CODES
                return item, "failed", "changed_during_copy" if changed else "storage_error"
            except Exception as exc:
                logger.warning("storage_copy.object_failed", error=type(exc).__name__)
                return item, "failed", "storage_error"

        pending: set[Future[tuple[SourceObject, Outcome, str]]] = set()
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for item in items:
                pending.add(pool.submit(guarded, item))
                if len(pending) >= self.workers * 4:
                    finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                    yield from (future.result() for future in finished)
            yield from (future.result() for future in pending)

    @staticmethod
    def _record(result: CopyResult, item: SourceObject, outcome: Outcome, reason: str) -> None:
        if outcome == "failed":
            result.failures.append(Failure(item.key, reason))
            return
        setattr(result, outcome, getattr(result, outcome) + 1)
        if outcome == "copied":
            result.copied_bytes += item.size

    def _present(self, item: SourceObject) -> bool:
        """An earlier run copied and verified exactly this version of the object."""
        head = _head(self.target, self.target_bucket, item.key)
        if head is None or int(head["ContentLength"]) != item.size:
            return False
        metadata = head.get("Metadata") or {}
        return metadata.get(META_ETAG) == item.etag and META_SHA256 in metadata

    def _plan(self, item: SourceObject) -> tuple[Outcome, str]:
        return ("unchanged" if self._present(item) else "to_copy"), ""

    def _copy(self, item: SourceObject) -> tuple[Outcome, str]:
        if self._present(item):
            return "unchanged", ""
        with tempfile.NamedTemporaryFile(prefix="rudix-copy-", dir=self.work_dir) as local:
            response = self.source.get_object(
                Bucket=self.source_bucket, Key=item.key, IfMatch=f'"{item.etag}"'
            )
            sha256, size = _read(response["Body"], local.file)
            if size != item.size:
                return "failed", "changed_during_copy"
            local.flush()
            extra: dict[str, Any] = {
                name: response[name] for name in _COPIED_HEADERS if response.get(name)
            }
            extra["Metadata"] = {
                **(response.get("Metadata") or {}),
                META_ETAG: item.etag,
                META_SHA256: sha256,
            }
            self.target.upload_file(local.name, self.target_bucket, item.key, ExtraArgs=extra)
        if self._hash(self.target, self.target_bucket, item.key) != (sha256, size):
            # Without this, the metadata would make the next run trust a bad copy.
            self.target.delete_object(Bucket=self.target_bucket, Key=item.key)
            return "failed", "hash_differs"
        return "copied", ""

    def _check(self, item: SourceObject) -> tuple[Outcome, str]:
        if _head(self.target, self.target_bucket, item.key) is None:
            return "failed", "missing_in_target"
        expected = self._hash(self.source, self.source_bucket, item.key)
        if self._hash(self.target, self.target_bucket, item.key) != expected:
            return "failed", "hash_differs"
        return "verified", ""

    @staticmethod
    def _hash(client: Any, bucket: str, key: str) -> tuple[str, int]:
        return _read(client.get_object(Bucket=bucket, Key=key)["Body"])

    def _compare_target(self, result: CopyResult, source_keys: set[str], *, remove: bool) -> None:
        """Count objects only the target has; remove the ones an earlier run copied if asked.

        A file deleted at the source after a first run must not come back to life through its
        copy. Objects without this tool's metadata (new uploads) are never touched, and an
        empty source listing never removes anything.
        """
        for item in list(list_source_objects(self.target, self.target_bucket)):
            if item.key in source_keys:
                continue
            result.target_only += 1
            head = _head(self.target, self.target_bucket, item.key) or {}
            if META_ETAG not in (head.get("Metadata") or {}):
                continue
            result.stale += 1
            if remove and source_keys:
                self.target.delete_object(Bucket=self.target_bucket, Key=item.key)
                result.stale_removed += 1
