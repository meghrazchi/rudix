"""Verified copy between two S3 stores (ADR 0002), with an in-memory store."""

from __future__ import annotations

import hashlib
import io
import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from backup_support import FakeS3, load_script
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from pydantic import SecretStr

from app.clients import factory
from app.ops.storage_copy import (
    META_ETAG,
    META_SHA256,
    CopyResult,
    StorageCopy,
    unsafe_key,
)

BUCKET = "documents"


def _error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "Op")


class Store(FakeS3):
    """FakeS3 plus what the copy needs: HEAD, If-Match, headers, metadata."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.corrupt: set[str] = set()
        self.errors: dict[tuple[str, str], Exception] = {}

    def add(self, key: str, data: bytes, **headers: Any) -> None:
        self.objects[(BUCKET, key)] = data
        self.extra[(BUCKET, key)] = headers

    def _response(self, key: str) -> dict[str, Any]:
        if (BUCKET, key) not in self.objects:
            raise _error("404")
        data = self.objects[(BUCKET, key)]
        return {**self.extra.get((BUCKET, key), {}), "ContentLength": len(data)}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if error := self.errors.get(("head", Key)):
            raise error
        return self._response(Key)

    def get_object(self, *, Bucket: str, Key: str, IfMatch: str | None = None) -> dict[str, Any]:
        if error := self.errors.get(("get", Key)):
            raise error
        response = self._response(Key)
        data = self.objects[(BUCKET, Key)]
        if IfMatch is not None and IfMatch != f'"{hashlib.md5(data).hexdigest()}"':
            raise _error("PreconditionFailed")
        return {**response, "Body": io.BytesIO(data)}

    def upload_file(self, *args: Any, ExtraArgs: dict[str, Any], **_: Any) -> None:
        filename, bucket, key = args
        data = Path(filename).read_bytes()
        self.objects[(bucket, key)] = data + b"!" if key in self.corrupt else data
        self.extra[(bucket, key)] = ExtraArgs


def _copy(source: Store, target: Store, **kwargs: Any) -> StorageCopy:
    return StorageCopy(
        source=source, source_bucket=BUCKET, target=target, target_bucket=BUCKET, **kwargs
    )


def _source(count: int = 5) -> Store:
    source = Store(page_size=2)
    for index in range(count):
        source.add(f"uploads/o/{index}.pdf", b"x" * index)
    return source


def test_dry_run_writes_nothing_then_copy_and_check(tmp_path: Path) -> None:
    source, target = _source(), Store()
    source.add(
        "uploads/o/meta.txt",
        b"text",
        ContentType="text/plain",
        CacheControl="private",
        Metadata={"origin": "upload"},
    )
    before = dict(source.objects)

    plan = _copy(source, target).run("dry_run")
    assert (plan.ok, plan.to_copy, plan.copied, target.objects) == (True, 6, 0, {})

    done: list[int] = []
    copied = _copy(source, target, work_dir=tmp_path, progress=done.append).run("copy")
    assert copied.ok and copied.copied == 6
    assert copied.source_objects == 6
    assert copied.source_bytes == copied.copied_bytes == 0 + 1 + 2 + 3 + 4 + 4
    assert done == [1, 2, 3, 4, 5, 6]
    assert target.objects == source.objects == before
    kept = target.extra[(BUCKET, "uploads/o/meta.txt")]
    assert kept["ContentType"] == "text/plain" and kept["CacheControl"] == "private"
    assert kept["Metadata"] == {
        "origin": "upload",
        META_ETAG: hashlib.md5(b"text").hexdigest(),
        META_SHA256: hashlib.sha256(b"text").hexdigest(),
    }
    assert list(tmp_path.iterdir()) == []
    # The source was only listed and read.
    assert set(source.calls) == {"list_objects_v2"}

    checked = _copy(source, target).run("check")
    assert checked.ok and checked.verified == 6


def test_a_second_run_continues_and_copies_changed_objects() -> None:
    source, target = _source(), Store()
    source.errors[("get", "uploads/o/3.pdf")] = _error("SlowDown")
    first = _copy(source, target).run("copy")
    assert (first.copied, [f.reason for f in first.failures]) == (4, ["storage_error"])

    source.errors.clear()
    source.add("uploads/o/1.pdf", b"new content")  # another size
    source.add("uploads/o/2.pdf", b"yy")  # same size, other content
    second = _copy(source, target).run("copy")
    assert second.ok and (second.copied, second.unchanged) == (3, 2)
    assert target.objects == source.objects


def test_a_copy_that_reads_back_differently_is_removed_and_reported() -> None:
    source, target = _source(3), Store()
    target.corrupt.add("uploads/o/2.pdf")
    result = _copy(source, target).run("copy")
    assert [(f.key, f.reason) for f in result.failures] == [("uploads/o/2.pdf", "hash_differs")]
    assert (BUCKET, "uploads/o/2.pdf") not in target.objects
    assert result.summary()["failure_reasons"] == {"hash_differs": 1}
    assert "2.pdf" not in json.dumps(result.summary())


def test_objects_that_change_during_the_copy_are_reported() -> None:
    class Moving(Store):
        def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
            page = super().list_objects_v2(**kwargs)
            for item in page["Contents"]:
                if item["Key"].endswith("1.pdf"):
                    item["ETag"] = '"older"'
                if item["Key"].endswith("2.pdf"):
                    item["Size"] = 99
            return page

    source = Moving()
    source.objects = dict(_source(3).objects)
    result = _copy(source, Store()).run("copy")
    assert sorted((f.key[-5:], f.reason) for f in result.failures) == [
        ("1.pdf", "changed_during_copy"),
        ("2.pdf", "changed_during_copy"),
    ]


def test_check_finds_missing_and_different_objects() -> None:
    source, target = _source(3), Store()
    _copy(source, target).run("copy")
    del target.objects[(BUCKET, "uploads/o/0.pdf")]
    target.objects[(BUCKET, "uploads/o/2.pdf")] = b"zz"
    result = _copy(source, target).run("check")
    assert result.verified == 1
    assert sorted(f.reason for f in result.failures) == ["hash_differs", "missing_in_target"]


def test_unsupported_keys_and_unexpected_errors_fail_without_stopping() -> None:
    assert [unsafe_key(key) for key in ("a//b", "/a", "a/../b", "a/./b", "", "a/b", "a/")] == [
        True,
        True,
        True,
        True,
        True,
        False,
        False,
    ]
    source, target = _source(2), Store()
    source.add("a//b", b"1")
    source.errors[("get", "uploads/o/0.pdf")] = ValueError("secret detail")
    result = _copy(source, target).run("copy")
    assert sorted(f.reason for f in result.failures) == ["storage_error", "unsupported_key"]
    target.errors[("head", "uploads/o/1.pdf")] = _error("AccessDenied")
    assert _copy(_source(2), target).run("dry_run").failures[0].reason == "storage_error"


def test_only_own_copies_are_removed_when_the_source_object_is_gone() -> None:
    source, target = _source(3), Store()
    _copy(source, target).run("copy")
    target.add("uploads/o/new.pdf", b"uploaded after the switch")
    del source.objects[(BUCKET, "uploads/o/1.pdf")]

    seen = _copy(source, target).run("copy")
    assert (seen.target_only, seen.stale, seen.stale_removed) == (2, 1, 0)
    checked = _copy(source, target).run("check", remove_stale=True)
    assert checked.stale_removed == 0
    removed = _copy(source, target).run("copy", remove_stale=True)
    assert removed.stale_removed == 1
    assert target.keys(BUCKET) == ["uploads/o/0.pdf", "uploads/o/2.pdf", "uploads/o/new.pdf"]
    # An empty listing (wrong bucket, broken source) never empties the target.
    assert _copy(Store(), target).run("copy", remove_stale=True).stale_removed == 0


def test_many_objects_keep_a_bounded_queue() -> None:
    source, target = _source(40), Store()
    assert _copy(source, target, workers=2).run("copy").copied == 40


# --- command ------------------------------------------------------------------------------


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        object_storage_endpoint="http://seaweedfs:8333/",
        object_storage_bucket=BUCKET,
        object_storage_access_key="app",
        object_storage_secret_key=SecretStr("app-secret"),
        dependency_connect_timeout_seconds=1.0,
        dependency_read_timeout_seconds=1.0,
    )


def _main(
    argv: list[str], stores: dict[str, Any], **kwargs: Any
) -> tuple[int, str, str, list[dict[str, Any]]]:
    connections: list[dict[str, Any]] = []

    def connect(_config: Any, **options: Any) -> Any:
        connections.append(options)
        store = stores[options["endpoint"].rstrip("/")]
        if isinstance(store, Exception):
            raise store
        return store

    out, err = io.StringIO(), io.StringIO()
    script = load_script("storage_copy")
    code = script.main(argv, client=connect, out=out, err=err, **{"config": _config(), **kwargs})
    return code, out.getvalue(), err.getvalue(), connections


def test_command_copies_with_app_credentials_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target = _source(3), Store()
    stores = {"http://minio-source:9000": source, "http://seaweedfs:8333": target}
    argv = ["--source-endpoint", "http://minio-source:9000"]
    code, out, _, connections = _main([*argv, "--dry-run"], stores)
    assert code == 0 and json.loads(out)["to_copy"] == 3
    assert {c["access_key"] for c in connections} == {"app"}

    monkeypatch.setenv("STORAGE_COPY_SOURCE_ACCESS_KEY", "old")
    monkeypatch.setenv("STORAGE_COPY_SOURCE_SECRET_KEY", "old-secret")
    source.add("a//b", b"1")
    report = tmp_path / "failed.jsonl"
    code, out, err, connections = _main([*argv, "--report", str(report)], stores)
    assert code == 1 and "Run the same command again" in err
    assert "a//b" not in out + err
    assert [c["access_key"] for c in connections] == ["old", "app"]
    assert json.loads(report.read_text()) == {"reason": "unsupported_key", "key": "a//b"}
    assert stat.S_IMODE(report.stat().st_mode) == 0o600

    del source.objects[(BUCKET, "a//b")]
    code, out, _, _ = _main([*argv, "--check"], stores)
    assert code == 0 and json.loads(out)["verified"] == 3


def test_command_refuses_the_same_store_and_hides_error_details() -> None:
    code, out, err, _ = _main(["--source-endpoint", "http://seaweedfs:8333"], {})
    assert (code, out) == (1, "") and "same store" in err
    stores = {"http://minio-source:9000": RuntimeError("http://user:pass@minio-source")}
    code, _, err, _ = _main(["--source-endpoint", "http://minio-source:9000"], stores)
    assert code == 1 and err == "storage copy stopped: RuntimeError\n"


def test_command_prints_progress_and_reads_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "object_storage_bucket", BUCKET)
    stores = {"http://old:1": _source(500), "http://new:2": Store()}
    argv = ["--source-endpoint", "http://old:1", "--target-endpoint", "http://new:2"]
    code, out, err, _ = _main(argv, stores, config=None)
    assert code == 0 and json.loads(out)["copied"] == 500
    assert "500 objects done" in err


def test_copy_client_waits_longer_and_retries() -> None:
    client = factory.create_storage_copy_client(
        _config(),  # type: ignore[arg-type]
        endpoint="http://127.0.0.1:1",
        access_key="a",
        secret_key="b",
        max_connections=7,
    )
    options = client.meta.config
    assert (options.read_timeout, options.connect_timeout) == (60.0, 5.0)
    assert options.max_pool_connections == 7 and options.s3["addressing_style"] == "path"
    client.close()


def test_result_defaults_to_ok() -> None:
    assert CopyResult(mode="check").ok
