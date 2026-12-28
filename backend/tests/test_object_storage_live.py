"""Everything Rudix asks of its object storage, against a real S3 store (ADR 0002).

Marked ``requires_object_storage``: skipped unless ``TEST_OBJECT_STORAGE_URL`` is set.
CI runs it against the pinned SeaweedFS (``object-storage`` job of ``backend-postgres.yml``),
started by ``infra/seaweedfs/start.sh`` exactly as in the compose files. Locally:

    TEST_OBJECT_STORAGE_URL=http://127.0.0.1:8333 make test-object-storage

``TEST_OBJECT_STORAGE_ACCESS_KEY`` / ``_SECRET_KEY`` name an administrator, because every test
works in its own new bucket and removes it. The tests of the limited credentials also need
``TEST_OBJECT_STORAGE_BUCKET`` and the ``..._APP_*``, ``..._DOCPROC_*`` and
``..._READONLY_*`` pairs. ``TEST_OBJECT_STORAGE_MINIO_URL`` names a MinIO with the same
administrator for the test of the upgrade.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from backup_support import load_script, make_key
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from pydantic import AnyHttpUrl, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import export_job
from app.clients import object_storage
from app.clients import object_storage_client as storage_client_module
from app.clients.factory import create_object_storage_client, create_storage_copy_client
from app.core.config import settings
from app.domains.portability.services import archive_storage
from app.models.enums import OrganizationRole
from app.ops.backup import objects as objects_backup
from app.ops.backup import restore as restore_ops
from app.ops.backup.store import BackupStore
from app.ops.storage_copy import StorageCopy
from app.workers.base_task import PermanentTaskError
from app.workers.ingestion import storage as ingestion_storage
from tests.list_endpoint_seed import api_client, configure_app_auth, seed_tenant

pytestmark = pytest.mark.requires_object_storage

MIB = 1024 * 1024


def _environment(name: str) -> str:
    value = os.environ.get(f"TEST_OBJECT_STORAGE_{name}", "").strip()
    if not value:
        pytest.skip(f"TEST_OBJECT_STORAGE_{name} is not set")
    return value


def _client(monkeypatch: pytest.MonkeyPatch, identity: str = "") -> Any:
    """The application's own client factory with its request timeouts."""
    monkeypatch.setattr(settings, "object_storage_endpoint", AnyHttpUrl(_environment("URL")))
    monkeypatch.setattr(
        settings, "object_storage_access_key", _environment(f"{identity}ACCESS_KEY")
    )
    secret = SecretStr(_environment(f"{identity}SECRET_KEY"))
    monkeypatch.setattr(settings, "object_storage_secret_key", secret)
    # A busy CI machine is not what these tests measure; the defaults are 1 second.
    monkeypatch.setattr(settings, "dependency_read_timeout_seconds", 20.0)
    return create_object_storage_client(settings)


def _empty(client: Any, bucket: str) -> None:
    def delete(item: dict[str, Any]) -> None:
        version = {"VersionId": item["VersionId"]} if "VersionId" in item else {}
        client.delete_object(Bucket=bucket, Key=item["Key"], **version)

    # One answer names at most 1,000 objects.
    with ThreadPoolExecutor(max_workers=8) as pool:
        while True:
            listed = client.list_object_versions(Bucket=bucket)
            versions = [*listed.get("Versions", []), *listed.get("DeleteMarkers", [])]
            if not versions:
                break
            list(pool.map(delete, versions))
        while found := client.list_objects_v2(Bucket=bucket).get("Contents", []):
            list(pool.map(delete, found))


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    s3 = _client(monkeypatch)
    yield s3
    s3.close()


@pytest.fixture
def make_bucket(client: Any) -> Iterator[Any]:
    names: list[str] = []

    def make() -> str:
        name = f"rudix-test-{uuid4().hex[:12]}"
        client.create_bucket(Bucket=name)
        names.append(name)
        return name

    yield make
    for name in names:
        _empty(client, name)
        client.delete_bucket(Bucket=name)


@pytest.fixture
def bucket(make_bucket: Any, client: Any, monkeypatch: pytest.MonkeyPatch) -> str:
    """A new bucket that the application code of this test uses."""
    name = str(make_bucket())
    monkeypatch.setattr(settings, "object_storage_bucket", name)
    monkeypatch.setattr(storage_client_module, "object_storage_client", client)
    return name


def _code(call: Any, **kwargs: Any) -> str:
    with pytest.raises(ClientError) as caught:
        call(**kwargs)
    return str(caught.value.response["Error"]["Code"])


def test_startup_creates_the_bucket_once(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    name = f"rudix-test-{uuid4().hex[:12]}"
    monkeypatch.setattr(settings, "object_storage_bucket", name)
    monkeypatch.setattr(settings, "object_storage_bootstrap_bucket", True)
    monkeypatch.setattr(storage_client_module, "object_storage_client", None)
    storage_client_module.init_object_storage()
    try:
        assert storage_client_module.check_object_storage_health() is True
        storage_client_module.ensure_object_storage_bucket()  # the bucket exists: nothing to do
    finally:
        storage_client_module.close_object_storage()
        client.delete_bucket(Bucket=name)


def test_put_head_get_delete_and_error_codes(client: Any, bucket: str) -> None:
    key = "uploads/org/user/doc.txt"
    client.put_object(
        Bucket=bucket, Key=key, Body=b"hello", ContentType="text/plain", ContentLength=5
    )
    head = client.head_object(Bucket=bucket, Key=key)
    assert (head["ContentLength"], head["ContentType"]) == (5, "text/plain")
    assert head["ETag"] == f'"{hashlib.md5(b"hello").hexdigest()}"'
    assert client.get_object(Bucket=bucket, Key=key)["Body"].read() == b"hello"
    client.put_object(Bucket=bucket, Key="uploads/empty", Body=b"")
    assert client.get_object(Bucket=bucket, Key="uploads/empty")["Body"].read() == b""

    client.delete_object(Bucket=bucket, Key=key)
    client.delete_object(Bucket=bucket, Key=key)  # deleting twice is no error
    assert _code(client.get_object, Bucket=bucket, Key=key) == "NoSuchKey"
    assert _code(client.head_object, Bucket=bucket, Key=key) == "404"
    missing = f"rudix-test-{uuid4().hex[:12]}"
    assert _code(client.head_bucket, Bucket=missing) == "404"
    assert _code(client.get_object, Bucket=missing, Key=key) == "NoSuchBucket"
    # A misspelled bucket name must not create a bucket.
    assert _code(client.put_object, Bucket=missing, Key=key, Body=b"x") == "NoSuchBucket"


def test_conditional_and_range_reads(client: Any, bucket: str) -> None:
    etag = client.put_object(Bucket=bucket, Key="a", Body=b"0123456789")["ETag"]
    get = client.get_object
    assert get(Bucket=bucket, Key="a", IfMatch=etag)["Body"].read() == b"0123456789"
    assert _code(get, Bucket=bucket, Key="a", IfMatch='"other"') == "PreconditionFailed"
    assert _code(get, Bucket=bucket, Key="a", IfNoneMatch=etag) == "304"
    part = get(Bucket=bucket, Key="a", Range="bytes=2-4")
    assert part["Body"].read() == b"234" and part["ContentRange"] == "bytes 2-4/10"
    assert get(Bucket=bucket, Key="a", Range="bytes=-3")["Body"].read() == b"789"
    assert _code(get, Bucket=bucket, Key="a", Range="bytes=50-") == "InvalidRange"
    put = client.put_object
    assert _code(put, Bucket=bucket, Key="a", Body=b"", IfNoneMatch="*") == "PreconditionFailed"


def test_multipart_upload_copy_and_abort(client: Any, bucket: str, tmp_path: Path) -> None:
    data = os.urandom(17 * MIB)
    path = tmp_path / "archive"
    path.write_bytes(data)
    client.upload_file(str(path), bucket, "file", ExtraArgs={"Metadata": {"a": "b"}})
    head = client.head_object(Bucket=bucket, Key="file")
    assert head["ETag"].endswith('-3"') and head["Metadata"] == {"a": "b"}
    client.upload_fileobj(io.BytesIO(data), bucket, "stream")
    client.copy_object(Bucket=bucket, Key="copy", CopySource={"Bucket": bucket, "Key": "file"})
    for key in ("file", "stream", "copy"):
        assert client.get_object(Bucket=bucket, Key=key)["Body"].read() == data
    across = client.get_object(
        Bucket=bucket, Key="file", Range=f"bytes={8 * MIB - 5}-{8 * MIB + 4}"
    )
    assert across["Body"].read() == data[8 * MIB - 5 : 8 * MIB + 5]

    upload = client.create_multipart_upload(Bucket=bucket, Key="aborted")["UploadId"]
    client.upload_part(Bucket=bucket, Key="aborted", UploadId=upload, PartNumber=1, Body=b"x")
    client.abort_multipart_upload(Bucket=bucket, Key="aborted", UploadId=upload)
    assert client.list_multipart_uploads(Bucket=bucket).get("Uploads", []) == []
    listed = client.list_objects_v2(Bucket=bucket)["Contents"]
    assert [item["Key"] for item in listed] == ["copy", "file", "stream"]


def test_listing_pages_and_prefix_delete(client: Any, bucket: str) -> None:
    keys = [f"uploads/o/{index:04d}" for index in range(1005)]
    for key in keys:
        client.put_object(Bucket=bucket, Key=key, Body=b"x")
    client.put_object(Bucket=bucket, Key="uploads/other/1", Body=b"x")
    first = client.list_objects_v2(Bucket=bucket, Prefix="uploads/o/")
    assert first["IsTruncated"] is True and len(first["Contents"]) == 1000
    listed = [item.key for item in objects_backup.list_source_objects(client, bucket)]
    assert listed == [*keys, "uploads/other/1"]
    removed = ingestion_storage._delete_objects_by_prefix(bucket=bucket, prefix="uploads/o/")
    assert removed == 1005
    left = client.list_objects_v2(Bucket=bucket)["Contents"]
    assert [item["Key"] for item in left] == ["uploads/other/1"]


def test_unusual_key_characters_survive(client: Any, bucket: str) -> None:
    keys = sorted(["a/ü ص 文 +&?#%.pdf", "a/file", "a/file/child", "a/x=y@z:1.txt"])
    for key in keys:
        client.put_object(Bucket=bucket, Key=key, Body=key.encode())
    assert [i["Key"] for i in client.list_objects_v2(Bucket=bucket)["Contents"]] == keys
    for key in keys:
        assert client.get_object(Bucket=bucket, Key=key)["Body"].read() == key.encode()


def test_checksums_of_current_boto3(client: Any, bucket: str) -> None:
    default = client.put_object(Bucket=bucket, Key="default", Body=b"x")
    assert default["ChecksumCRC32"]  # boto3 adds it since 1.36
    digest = base64.b64encode(hashlib.sha256(b"x").digest()).decode()
    client.put_object(Bucket=bucket, Key="sha", Body=b"x", ChecksumSHA256=digest)
    head = client.head_object(Bucket=bucket, Key="sha", ChecksumMode="ENABLED")
    assert head["ChecksumSHA256"] == digest
    wrong = base64.b64encode(bytes(32)).decode()
    code = _code(client.put_object, Bucket=bucket, Key="bad", Body=b"x", ChecksumSHA256=wrong)
    assert code in {"BadDigest", "XAmzContentChecksumMismatch"}
    assert _code(client.head_object, Bucket=bucket, Key="bad") == "404"


async def test_streamed_reads(client: Any, bucket: str) -> None:
    data = os.urandom(3 * MIB + 7)
    await object_storage.put_object(client, Bucket=bucket, Key="doc", Body=data)
    stored = await object_storage.get_object(client, Bucket=bucket, Key="doc")
    chunks = [chunk async for chunk in stored.iter_chunks()]
    await stored.close()
    assert len(chunks) > 1 and b"".join(chunks) == data
    with ingestion_storage.download_to_tempfile(bucket, "doc") as path:
        assert path.read_bytes() == data
    with (
        pytest.raises(PermanentTaskError),
        ingestion_storage.download_to_tempfile(bucket, "missing"),
    ):
        pass


async def test_avatar_upload_and_presigned_address(
    client: Any, bucket: str, monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    configure_app_auth(monkeypatch)
    tenant = await seed_tenant(db_session, role=OrganizationRole.member)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    async with api_client(monkeypatch, db_session) as http:
        response = await http.post(
            "/api/v1/me/avatar",
            headers=tenant.headers,
            files={"file": ("a.png", png, "image/png")},
        )
        assert response.status_code == 200, response.text
        address = response.json()["avatar_url"]
        with urllib.request.urlopen(address, timeout=20) as answer:
            assert answer.read() == png
        with pytest.raises(urllib.error.HTTPError) as unsigned:
            urllib.request.urlopen(address.split("?")[0], timeout=20)
        assert unsigned.value.code == 403
        removed = await http.delete("/api/v1/me/avatar", headers=tenant.headers)
        assert removed.status_code == 204
    assert client.list_objects_v2(Bucket=bucket).get("Contents", []) == []


async def test_portability_archives(client: Any, bucket: str, tmp_path: Path) -> None:
    organization, job = uuid4(), uuid4()
    key = archive_storage.archive_object_key(organization, job)
    data = os.urandom(9 * MIB)
    (tmp_path / "archive").write_bytes(data)
    await export_job._upload(client, str(tmp_path / "archive"), key)
    whole = await archive_storage.open_download(client, key, None)
    assert whole.status_code == 200
    assert b"".join([chunk async for chunk in whole.chunks]) == data
    part = await archive_storage.open_download(client, key, "bytes=100-199")
    assert part.status_code == 206
    assert b"".join([chunk async for chunk in part.chunks]) == data[100:200]
    assert await archive_storage.delete_job_objects(client, organization, job) == 1
    with pytest.raises(archive_storage.ArchiveNotFound):
        await archive_storage.open_download(client, key, None)


def test_versioning_keeps_and_restores_old_content(client: Any, bucket: str) -> None:
    client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    assert client.get_bucket_versioning(Bucket=bucket)["Status"] == "Enabled"
    first = client.put_object(Bucket=bucket, Key="d", Body=b"one")["VersionId"]
    client.put_object(Bucket=bucket, Key="d", Body=b"two")
    assert client.get_object(Bucket=bucket, Key="d")["Body"].read() == b"two"
    client.delete_object(Bucket=bucket, Key="d")
    assert _code(client.get_object, Bucket=bucket, Key="d") == "NoSuchKey"
    assert client.list_objects_v2(Bucket=bucket).get("Contents", []) == []
    versions = client.list_object_versions(Bucket=bucket, Prefix="d")
    assert (len(versions["Versions"]), len(versions["DeleteMarkers"])) == (2, 1)
    old = client.get_object(Bucket=bucket, Key="d", VersionId=first)["Body"].read()
    assert old == b"one"
    marker = versions["DeleteMarkers"][0]["VersionId"]
    client.delete_object(Bucket=bucket, Key="d", VersionId=marker)
    assert client.get_object(Bucket=bucket, Key="d")["Body"].read() == b"two"


def test_backup_and_restore(
    client: Any, bucket: str, make_bucket: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {f"uploads/o/{index}.bin": os.urandom(1000 * index) for index in range(4)}
    files["uploads/o/big.bin"] = os.urandom(9 * MIB)
    for key, data in files.items():
        client.put_object(Bucket=bucket, Key=key, Body=data)
    store = BackupStore(client, bucket=make_bucket(), prefix="rudix", sse="none")
    options = {"source_client": client, "source_bucket": bucket, "work_dir": tmp_path / "work"}
    _, stats = objects_backup.mirror_objects(store, make_key(), **options)
    assert (stats.copied, stats.unchanged) == (5, 0)
    client.delete_object(Bucket=bucket, Key="uploads/o/0.bin")
    _, stats = objects_backup.mirror_objects(store, make_key(), **options)
    assert (stats.copied, stats.unchanged, stats.removed) == (0, 4, 1)

    out = tmp_path / "restored"
    result = restore_ops.restore_objects(store, [make_key()], object_key=None, out_dir=out)
    assert len(result.files) == 4
    del files["uploads/o/0.bin"]
    assert {str(p.relative_to(out)): p.read_bytes() for p in result.files} == files


def test_storage_copy_moves_a_bucket(client: Any, bucket: str, make_bucket: Any) -> None:
    target = make_bucket()
    for index in range(20):
        client.put_object(
            Bucket=bucket, Key=f"uploads/{index}", Body=os.urandom(index), ContentType="text/plain"
        )
    client.upload_fileobj(io.BytesIO(os.urandom(17 * MIB)), bucket, "uploads/large")
    copy = StorageCopy(source=client, source_bucket=bucket, target=client, target_bucket=target)
    assert copy.run("dry_run").to_copy == 21
    first = copy.run("copy")
    assert first.ok and first.copied == 21
    client.put_object(Bucket=bucket, Key="uploads/3", Body=b"new")
    client.delete_object(Bucket=bucket, Key="uploads/4")
    second = copy.run("copy", remove_stale=True)
    assert (second.copied, second.unchanged, second.stale_removed) == (1, 19, 1)
    checked = copy.run("check")
    assert checked.ok and checked.verified == 20 and checked.target_only == 0
    assert client.head_object(Bucket=target, Key="uploads/3")["ContentType"]


def test_storage_copy_command(
    client: Any, bucket: str, make_bucket: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    client.put_object(Bucket=bucket, Key="uploads/1", Body=b"x")
    url = _environment("URL")
    argv = ["--source-endpoint", url, "--source-bucket", bucket, "--target-bucket", make_bucket()]
    script = load_script("storage_copy")
    assert script.main(argv, out=(out := io.StringIO())) == 0
    assert json.loads(out.getvalue())["copied"] == 1
    assert script.main([*argv, "--check"], out=(out := io.StringIO())) == 0
    assert json.loads(out.getvalue())["verified"] == 1


def _contents(client: Any, bucket: str) -> dict[str, tuple[str, str, int]]:
    """Every object of the bucket: hash, content type and time of the last change."""
    found = {}
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            answer = client.get_object(Bucket=bucket, Key=item["Key"])
            digest = hashlib.sha256(answer["Body"].read()).hexdigest()
            found[item["Key"]] = (digest, answer["ContentType"], item["LastModified"].timestamp())
    return found


# More than 1,000 files are copied, read again, and deleted.
@pytest.mark.timeout(180)
def test_files_move_from_a_real_minio(client: Any, make_bucket: Any) -> None:
    """The upgrade of an installation that ran with MinIO: nothing is lost or changed."""
    source = create_storage_copy_client(
        settings,
        endpoint=_environment("MINIO_URL"),
        access_key=_environment("ACCESS_KEY"),
        secret_key=_environment("SECRET_KEY"),
        max_connections=16,
    )
    old, new = f"rudix-test-{uuid4().hex[:12]}", make_bucket()
    source.create_bucket(Bucket=old)
    source.put_bucket_versioning(Bucket=old, VersioningConfiguration={"Status": "Enabled"})
    try:
        names = ["empty", "a b+c.pdf", "Vertrag Größe.docx", "قرارداد.pdf", "a/b/c/d.txt"]
        for size, name in enumerate(names):
            source.put_object(
                Bucket=old, Key=f"uploads/{name}", Body=b"x" * size, ContentType="application/pdf"
            )
        for index in range(1005):  # more than one page of the listing
            source.put_object(Bucket=old, Key=f"many/{index}", Body=str(index).encode())
        source.upload_fileobj(io.BytesIO(os.urandom(17 * MIB)), old, "uploads/large")
        before = _contents(source, old)
        copy = StorageCopy(source=source, source_bucket=old, target=client, target_bucket=new)
        assert copy.run("dry_run").to_copy == len(before) == 1011
        first = copy.run("copy")
        assert first.ok and first.copied == len(before)
        again = copy.run("copy")
        assert (again.copied, again.unchanged) == (0, len(before))
        checked = copy.run("check")
        assert checked.ok and checked.verified == len(before) and checked.target_only == 0
        after = _contents(client, new)
        assert {key: value[:2] for key, value in after.items()} == {
            key: value[:2] for key, value in before.items()
        }
        assert _contents(source, old) == before, "the source is not touched"
    finally:
        _empty(source, old)
        source.delete_bucket(Bucket=old)
        source.close()


def test_nothing_is_readable_without_a_signature(client: Any, bucket: str) -> None:
    client.put_object(Bucket=bucket, Key="secret", Body=b"x")
    for path in ("", bucket, f"{bucket}/secret", f"{bucket}/missing"):
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{_environment('URL').rstrip('/')}/{path}", timeout=20)
        assert caught.value.code == 403, path


def test_limited_credentials_stay_in_their_bucket(
    client: Any, bucket: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = _environment("BUCKET")
    client.put_object(Bucket=bucket, Key="other", Body=b"x")
    key = f"rudix-test/{uuid4()}"
    for identity in ("APP_", "DOCPROC_"):
        limited = _client(monkeypatch, identity)
        limited.head_bucket(Bucket=shared)
        limited.put_object(Bucket=shared, Key=key, Body=b"mine")
        assert limited.get_object(Bucket=shared, Key=key)["Body"].read() == b"mine"
        # /ready of the document-processing service needs 404, not 403, for a missing key.
        assert _code(limited.head_object, Bucket=shared, Key="docproc-readiness-probe") == "404"
        assert _code(limited.get_object, Bucket=bucket, Key="other") == "AccessDenied"
        assert _code(limited.put_object, Bucket=bucket, Key="x", Body=b"") == "AccessDenied"
        source = {"Bucket": bucket, "Key": "other"}
        assert (
            _code(limited.copy_object, Bucket=shared, Key=f"{key}-2", CopySource=source)
            == "AccessDenied"
        )
        public = {"Bucket": shared, "ACL": "public-read"}
        assert _code(limited.put_bucket_acl, **public) == "AccessDenied"
        assert _code(limited.create_bucket, Bucket="rudix-test-refused") == "AccessDenied"
    reader = _client(monkeypatch, "READONLY_")
    assert reader.get_object(Bucket=shared, Key=key)["Body"].read() == b"mine"
    assert _code(reader.put_object, Bucket=shared, Key=key, Body=b"") == "AccessDenied"
    assert _code(reader.delete_object, Bucket=shared, Key=key) == "AccessDenied"
    limited.delete_object(Bucket=shared, Key=key)
