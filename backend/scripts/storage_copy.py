#!/usr/bin/env python3
"""Copy the application bucket from one S3 store to another and verify it (ADR 0002).

    python scripts/storage_copy.py --source-endpoint http://minio-source:9000 --dry-run
    python scripts/storage_copy.py --source-endpoint http://minio-source:9000
    python scripts/storage_copy.py --source-endpoint http://minio-source:9000 --check

The target is the store Rudix uses (``OBJECT_STORAGE_ENDPOINT``, ``OBJECT_STORAGE_ACCESS_KEY``,
``OBJECT_STORAGE_SECRET_KEY``, ``OBJECT_STORAGE_BUCKET``); ``--target-endpoint`` names another one for a
rollback. Both sides use the application's credentials unless these are set in the
environment (never on the command line): ``STORAGE_COPY_SOURCE_ACCESS_KEY``,
``STORAGE_COPY_SOURCE_SECRET_KEY``, ``STORAGE_COPY_TARGET_ACCESS_KEY``,
``STORAGE_COPY_TARGET_SECRET_KEY``.

Nothing is written or deleted at the source. Run it again after an interruption: finished
objects are skipped. Prints one JSON line with counts. Exit 0 when everything matches, 1 when
an object failed or the run stopped, 2 for wrong arguments. ``--report`` writes the keys of
failed objects to a file only its owner can read. Runbook: docs/runbooks/MINIO_TO_SEAWEEDFS.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TextIO

if __package__ in (None, ""):
    # Running as a script puts scripts/ (not backend/) on sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.clients.factory import create_storage_copy_client
from app.ops.storage_copy import CopyResult, Mode, StorageCopy, StorageCopyError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Copy the Rudix files between two S3 stores.")
    parser.add_argument("--source-endpoint", required=True, help="address of the old store")
    parser.add_argument("--source-bucket", help="default: OBJECT_STORAGE_BUCKET")
    parser.add_argument("--target-endpoint", help="default: OBJECT_STORAGE_ENDPOINT")
    parser.add_argument("--target-bucket", help="default: OBJECT_STORAGE_BUCKET")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="only count what would be copied")
    mode.add_argument("--check", action="store_true", help="read both sides, compare hashes")
    parser.add_argument(
        "--remove-stale",
        action="store_true",
        help="remove copies whose original was deleted at the source since an earlier run",
    )
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 33), metavar="1-32")
    parser.add_argument("--work-dir", type=Path, help="directory for temporary files")
    parser.add_argument("--report", type=Path, help="file for the keys of failed objects")
    return parser


def _write_report(path: Path, result: CopyResult) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        for failure in result.failures:
            print(json.dumps({"reason": failure.reason, "key": failure.key}), file=handle)


def _run(
    args: argparse.Namespace, config: Any, err: TextIO, client: Callable[..., Any]
) -> CopyResult:
    target_endpoint = args.target_endpoint or str(config.object_storage_endpoint)
    source_bucket = args.source_bucket or config.object_storage_bucket
    target_bucket = args.target_bucket or config.object_storage_bucket
    if (args.source_endpoint.rstrip("/"), source_bucket) == (
        target_endpoint.rstrip("/"),
        target_bucket,
    ):
        raise StorageCopyError("source and target are the same store and bucket")

    def connect(side: str, endpoint: str) -> Any:
        prefix = f"STORAGE_COPY_{side}"
        return client(
            config,
            endpoint=endpoint,
            access_key=os.environ.get(f"{prefix}_ACCESS_KEY") or config.object_storage_access_key,
            secret_key=os.environ.get(f"{prefix}_SECRET_KEY")
            or config.object_storage_secret_key.get_secret_value(),
            max_connections=args.workers * 4,
        )

    def progress(done: int) -> None:
        if done % 500 == 0:
            print(f"{done} objects done", file=err)

    mode: Mode = "dry_run" if args.dry_run else "check" if args.check else "copy"
    return StorageCopy(
        source=connect("SOURCE", args.source_endpoint),
        source_bucket=source_bucket,
        target=connect("TARGET", target_endpoint),
        target_bucket=target_bucket,
        work_dir=args.work_dir,
        workers=args.workers,
        progress=progress,
    ).run(mode, remove_stale=args.remove_stale)


def main(
    argv: Sequence[str] | None = None,
    *,
    config: Any | None = None,
    client: Callable[..., Any] = create_storage_copy_client,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    args = _parser().parse_args(argv)
    if config is None:
        from app.core.config import settings

        config = settings
    try:
        result = _run(args, config, err, client)
        if args.report is not None:
            _write_report(args.report, result)
    except StorageCopyError as exc:
        print(f"storage copy stopped: {exc}", file=err)
        return 1
    except Exception as exc:  # provider errors may carry addresses; print the type only
        print(f"storage copy stopped: {type(exc).__name__}", file=err)
        return 1
    print(json.dumps(result.summary(), sort_keys=True), file=out)
    if not result.ok:
        print("Some objects failed. Run the same command again; see --report.", file=err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
