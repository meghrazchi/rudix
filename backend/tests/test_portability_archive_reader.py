"""R17-02: archive round trip, tampering, and hostile input handling."""

from __future__ import annotations

import gzip
import io
import random
from dataclasses import replace
from pathlib import Path

import pytest
from portability_archive_support import (
    CHUNK,
    PASSPHRASE,
    REPORT_BYTES,
    build_archive,
    fast_limits,
    file_entry,
    hostile,
    manifest_bytes,
    seal,
    tar_bytes,
    valid_members,
)

from app.domains.portability.archive import (
    ArchiveAuthError,
    ArchiveError,
    ArchiveFormatError,
    ArchiveIntegrityError,
    ArchiveReader,
    ArchiveUnsafeEntryError,
)
from app.domains.portability.archive import reader as reader_module
from app.domains.portability.archive.crypto import EncryptingSink
from app.domains.portability.archive.tarfmt import BLOCK

_RNG = random.Random(17)
ROWS = [{"id": f"id-{i}", "n": i, "text": _RNG.randbytes(40).hex()} for i in range(60)]


def read(data: bytes, passphrase: str = PASSPHRASE, **limits: int) -> ArchiveReader:
    return ArchiveReader(io.BytesIO(data), passphrase, fast_limits(**limits))


def code_of(data: bytes, **limits: int) -> str:
    with pytest.raises(ArchiveError) as info:
        read(data, **limits).verify()
    return info.value.code


# ----- round trip --------------------------------------------------------------------


def test_round_trip_bytes_source_and_path_source(tmp_path: Path) -> None:
    blob = b"hello object" * 500
    data = build_archive(
        tables={"documents": ROWS, "chunks": []},
        objects=[blob, blob, b"other"],
        vectors={"gen-1": [{"id": "p1", "vector": [0.5, 1.0]}]},
    )
    for source in (io.BytesIO(data), _write(tmp_path, data)):
        reader = ArchiveReader(source, PASSPHRASE, fast_limits())
        manifest = reader.verify()
        assert manifest.format_version == "2.0"
        assert reader.manifest is manifest and reader.report.excluded == []
        assert list(reader.iter_table_rows("documents")) == ROWS
        assert list(reader.iter_table_rows("chunks")) == []
        assert list(reader.iter_vector_rows("gen-1")) == [{"id": "p1", "vector": [0.5, 1.0]}]
        assert list(reader.iter_graph_nodes()) == [{"id": "n1"}]
        assert list(reader.iter_graph_relationships()) == [{"id": "r1"}]
        assert list(reader.iter_table_rows("missing_table")) == []
        objects = {sha: stream.read() for sha, stream in reader.iter_objects()}
        assert len(objects) == 2 and blob in objects.values()
        assert [e.rows for e in manifest.files if e.path == "tables/documents.ndjson"] == [60]


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "org.rudixorg"
    path.write_bytes(data)
    return path


def test_object_dedupe_and_empty_archive() -> None:
    data = build_archive(objects=[b"same", b"same"], graph=False)
    reader = read(data)
    manifest = reader.verify()
    assert [e.kind for e in manifest.files].count("object") == 1
    assert [m.path for m in reader.walk()].count("report.json") == 1


def test_output_is_deterministic_apart_from_random_header_and_chunks_stream() -> None:
    first = build_archive()
    second = build_archive()
    assert first != second  # fresh salt and nonce
    a, b = read(first), read(second)
    assert a.verify().file_list_sha256 == b.verify().file_list_sha256


def test_walk_requires_verify_and_properties_guard() -> None:
    reader = read(build_archive())
    for call in (lambda: reader.manifest, lambda: reader.report, lambda: list(reader.walk())):
        with pytest.raises(ArchiveFormatError) as info:
            call()
        assert info.value.code == "archive_not_verified"


def test_unreadable_path(tmp_path: Path) -> None:
    reader = ArchiveReader(tmp_path / "nope", PASSPHRASE, fast_limits())
    with pytest.raises(ArchiveFormatError) as info:
        reader.verify()
    assert info.value.code == "archive_unreadable"


def test_source_swapped_between_passes_is_detected(tmp_path: Path) -> None:
    path = _write(tmp_path, build_archive())
    reader = ArchiveReader(path, PASSPHRASE, fast_limits())
    reader.verify()
    other = io.BytesIO()
    assert reader._cipher is not None
    enc = EncryptingSink(other, reader._cipher)
    members = valid_members([("tables/x.ndjson", b'{"a":1}\n')])
    enc.write(gzip.compress(tar_bytes(members), mtime=0))
    enc.finish()
    path.write_bytes(other.getvalue())
    with pytest.raises(ArchiveIntegrityError) as info:
        list(reader.iter_table_rows("documents"))
    assert info.value.code == "archive_changed"


# ----- encryption ----------------------------------------------------------------------


def test_wrong_passphrase() -> None:
    with pytest.raises(ArchiveAuthError) as info:
        read(build_archive(), "another passphrase here").verify()
    assert info.value.code == "archive_decrypt_failed"
    assert "passphrase here" not in str(info.value)


def test_flip_a_byte_everywhere_is_detected() -> None:
    data = build_archive(tables={"documents": ROWS})
    assert len(data) > 3 * CHUNK
    for index in (60, len(data) // 2, len(data) - 1):
        tampered = bytearray(data)
        tampered[index] ^= 0x01
        with pytest.raises(ArchiveError):
            read(bytes(tampered)).verify()


def test_header_tamper_is_detected() -> None:
    data = bytearray(build_archive())
    data[9] ^= 0x01  # chunk size field
    with pytest.raises(ArchiveError):
        read(bytes(data)).verify()


def test_truncation_mid_chunk_and_on_chunk_boundary_and_empty() -> None:
    data = build_archive(tables={"documents": ROWS})
    sealed = CHUNK + 16
    boundary = 52 + sealed * 2  # header + two whole chunks
    for cut in (len(data) - 5, boundary, 52, 20):
        with pytest.raises(ArchiveError):
            read(data[:cut]).verify()
    assert code_of(data[:52]) == "archive_truncated"


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        (lambda d: b"NOTANARCH" + d[9:], "archive_not_an_archive"),
        (lambda d: d[:7], "archive_not_an_archive"),
        (lambda d: d[:8] + b"\x09" + d[9:], "archive_stream_version"),
        (lambda d: d[:9] + b"\x00\x00\x00\x00" + d[13:], "archive_format_invalid"),
        (lambda d: d[:13] + b"zstd\x00\x00\x00\x00" + d[21:], "archive_unknown_codec"),
        (lambda d: d[:13] + b"\xff\xfe\x00\x00\x00\x00\x00\x00" + d[21:], "archive_unknown_codec"),
        (lambda d: d[:21] + b"\x1e" + d[22:], "archive_kdf_invalid"),
        (lambda d: d[:21] + b"\x05" + d[22:], "archive_kdf_invalid"),
        (lambda d: d[:22] + b"\x00" + d[23:], "archive_kdf_invalid"),
        (lambda d: d[:23] + b"\x00" + d[24:], "archive_kdf_invalid"),
        (lambda d: d[:21] + b"\x14\x20" + d[23:], "archive_kdf_invalid"),
    ],
)
def test_header_validation(patch: object, code: str) -> None:
    data = build_archive()
    assert code_of(patch(data)) == code  # type: ignore[operator]


# ----- tar level hostile input ---------------------------------------------------------


@pytest.mark.parametrize("name", ["../evil", "/abs/evil", "a/../b", "tables//x.ndjson", "x\\y"])
def test_unsafe_paths(name: str) -> None:
    with pytest.raises(ArchiveUnsafeEntryError) as info:
        read(hostile([(name, b"x")])).verify()
    assert info.value.code == "archive_bad_path"


@pytest.mark.parametrize("name", ["extra.txt", "tables/UPPER.ndjson", "objects/short", "other/x"])
def test_unknown_top_level_paths(name: str) -> None:
    assert code_of(hostile([(name, b"x")])) == "archive_unknown_entry"


def test_symlink_member_is_rejected() -> None:
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        info = tarfile.TarInfo("tables/x.ndjson")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    assert code_of(seal(buf.getvalue())) == "archive_unsafe_entry"


def test_directory_and_prefix_members_are_rejected() -> None:
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        info = tarfile.TarInfo("tables")
        info.type = tarfile.DIRTYPE
        tar.addfile(info)
    assert code_of(seal(buf.getvalue())) == "archive_unsafe_entry"
    block = bytearray(tar_bytes([("tables/x.ndjson", b"")])[:BLOCK])
    block[345:350] = b"abcde"
    block[148:156] = b" " * 8
    block[148:156] = f"{sum(block):06o}".encode() + b"\x00 "
    assert code_of(seal(bytes(block) + b"\x00" * 1024)) == "archive_unsafe_entry"


def test_duplicate_entries() -> None:
    members = [("report.json", REPORT_BYTES), ("report.json", REPORT_BYTES)]
    assert code_of(hostile(members)) == "archive_duplicate_entry"


def test_entries_after_manifest() -> None:
    members = [*valid_members(), ("tables/late.ndjson", b"")]
    assert code_of(hostile(members)) == "archive_manifest_not_last"


def test_too_many_entries_and_oversize_entry_and_total_size() -> None:
    members = valid_members([("tables/a.ndjson", b'{"a":1}\n'), ("tables/b.ndjson", b"")])
    assert code_of(hostile(members), max_entries=2) == "archive_too_many_entries"
    big = hostile([("tables/a.ndjson", b'{"a":1}\n' * 400)])
    assert code_of(big, max_entry_bytes=1024) == "archive_entry_too_big"
    assert code_of(big, max_archive_bytes=2048) == "archive_too_large"


def test_compression_bomb_ratio() -> None:
    bomb = hostile([("objects/" + "0" * 64, b"\x00" * (8 * 1024 * 1024))])
    assert len(bomb) < 100_000
    assert code_of(bomb, max_compression_ratio=50) == "archive_compression_ratio"


def test_tar_truncated_and_bad_end_and_trailing_garbage() -> None:
    assert code_of(seal(tar_bytes(valid_members(), end=False))) == "archive_truncated"
    assert code_of(seal(tar_bytes(valid_members()) + b"junk")) == "archive_tar_invalid"
    padded = tar_bytes(valid_members())[:-BLOCK] + b"x" + b"\x00" * (BLOCK - 1)
    assert code_of(seal(padded)) == "archive_tar_invalid"
    after = tar_bytes(valid_members()) + b"\x00" * BLOCK + b"x"
    assert code_of(seal(after)) == "archive_tar_invalid"


def test_corrupt_compression() -> None:
    assert (
        code_of(seal(b"this is not gzip at all", compress=False)) == "archive_compression_invalid"
    )
    good = bytearray(gzip.compress(tar_bytes(valid_members()), mtime=0))
    good[len(good) // 2] ^= 0xFF
    sink = io.BytesIO()
    from portability_archive_support import new_cipher

    enc = EncryptingSink(sink, new_cipher(PASSPHRASE, fast_limits(), codec="gzip"))
    enc.write(bytes(good))
    enc.finish()
    assert code_of(sink.getvalue()) == "archive_compression_invalid"


# ----- manifest ------------------------------------------------------------------------


def test_manifest_missing() -> None:
    assert code_of(hostile([("report.json", REPORT_BYTES)])) == "archive_manifest_missing"


def _with_manifest(extra: list[tuple[str, bytes]], **overrides: object) -> bytes:
    body = [("report.json", REPORT_BYTES), *extra]
    files = [
        file_entry(
            n, d, "report" if n == "report.json" else "table", None if n == "report.json" else 1
        )
        for n, d in body
    ]
    return hostile([*body, ("manifest.json", manifest_bytes(files, **overrides))])


def test_manifest_variants() -> None:
    row = ("tables/t.ndjson", b'{"a":1}\n')
    assert read(_with_manifest([row])).verify().files[0].path == "report.json"
    assert code_of(_with_manifest([row], format_version="3.0")) == "archive_version_unsupported"
    assert code_of(_with_manifest([row], format_version="x")) == "archive_manifest_invalid"
    assert code_of(_with_manifest([row], source_organization_id="nope")) == (
        "archive_manifest_invalid"
    )
    assert code_of(_with_manifest([row], file_list_sha256="0" * 64)) == "archive_checksum_mismatch"
    minor = read(_with_manifest([row], format_version="2.7", future_field=1)).verify()
    assert minor.format_version == "2.7"


def test_manifest_json_problems() -> None:
    for raw in (b"{not json", b'{"a":1,"a":2}', b"NaN", b"[1]", b"\xff\xfe"):
        members = [("report.json", REPORT_BYTES), ("manifest.json", raw)]
        assert code_of(hostile(members)) in {"archive_json_invalid", "archive_manifest_invalid"}


def test_report_problems() -> None:
    report = file_entry("report.json", b"[1]", "report")
    members = [("report.json", b"[1]"), ("manifest.json", manifest_bytes([report]))]
    assert code_of(hostile(members)) == "archive_manifest_invalid"
    only = [("tables/t.ndjson", b'{"a":1}\n')]
    files = [file_entry(n, d, "table", 1) for n, d in only]
    assert code_of(hostile([*only, ("manifest.json", manifest_bytes(files))])) == (
        "archive_manifest_invalid"
    )


def test_file_list_mismatches() -> None:
    row = ("tables/t.ndjson", b'{"a":1}\n')
    report = file_entry("report.json", REPORT_BYTES, "report")
    good = file_entry(*row, "table", 1)
    bad_sha = good.model_copy(update={"sha256": "1" * 64})
    bad_size = good.model_copy(update={"size": 99})
    bad_rows = good.model_copy(update={"rows": 5})
    bad_obj = file_entry("objects/" + "a" * 64, b"data", "object")
    for files, members in (
        ([report], [("report.json", REPORT_BYTES), row]),  # unlisted member
        ([report, good, good], [("report.json", REPORT_BYTES), row]),  # path twice
        ([report, bad_sha], [("report.json", REPORT_BYTES), row]),
        ([report, bad_size], [("report.json", REPORT_BYTES), row]),
        ([report, bad_rows], [("report.json", REPORT_BYTES), row]),
        ([report, bad_obj], [("report.json", REPORT_BYTES), ("objects/" + "a" * 64, b"data")]),
        ([report, good, bad_obj], [("report.json", REPORT_BYTES), row]),  # listed, not present
    ):
        data = hostile([*members, ("manifest.json", manifest_bytes(files))])
        assert code_of(data) in {"archive_checksum_mismatch", "archive_manifest_invalid"}


def test_malformed_row_in_table_fails_verify() -> None:
    row = ("tables/t.ndjson", b'{"a":1}\n{"a":NaN}\n')
    report = file_entry("report.json", REPORT_BYTES, "report")
    files = [report, file_entry(*row, "table", 2)]
    data = hostile([("report.json", REPORT_BYTES), row, ("manifest.json", manifest_bytes(files))])
    assert code_of(data) == "archive_json_invalid"
    assert code_of(data, max_row_bytes=1024) == "archive_json_invalid"
    small = ("tables/t.ndjson", b'{"a":"' + b"x" * 2000 + b'"}\n')
    files = [report, file_entry(*small, "table", 1)]
    data = hostile([("report.json", REPORT_BYTES), small, ("manifest.json", manifest_bytes(files))])
    assert code_of(data, max_row_bytes=1024) == "archive_row_too_large"


def test_oversize_metadata_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader_module, "MAX_META_BYTES", 10)
    assert code_of(hostile(valid_members())) == "archive_entry_too_big"


def test_bufferedreader_never_reads_past_member() -> None:
    data = hostile(valid_members([("tables/t.ndjson", b'{"a":1}\n')]))
    reader = read(data)
    reader.verify()
    assert list(reader.iter_table_rows("t")) == [{"a": 1}]
    sizes = {m.path: m.size for m in reader.walk()}
    assert sizes["tables/t.ndjson"] == 8


def test_large_size_field_roundtrip_header_only() -> None:
    from app.domains.portability.archive.tarfmt import build_header, parse_header

    header = parse_header(build_header("tables/t.ndjson", 9 * 1024**3))
    assert header is not None and header.size == 9 * 1024**3
    assert replace(fast_limits(), scrypt_n=2048).scrypt_n == 2048


def test_swapped_for_a_different_archive_between_passes() -> None:
    first = io.BytesIO(build_archive())
    reader = ArchiveReader(first, PASSPHRASE, fast_limits())
    reader.verify()
    first.seek(0)
    first.write(build_archive())
    first.truncate()
    with pytest.raises(ArchiveIntegrityError) as info:
        list(reader.walk())
    assert info.value.code == "archive_changed"


def test_decrypting_stream_is_readable() -> None:
    from app.domains.portability.archive.crypto import DecryptingStream, open_cipher

    data = io.BytesIO(build_archive())
    cipher = open_cipher(data, PASSPHRASE, fast_limits())
    data.seek(0)
    assert DecryptingStream(data, cipher).readable()
