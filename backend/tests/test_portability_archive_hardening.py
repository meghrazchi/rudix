"""Regression tests for the R17-02 review findings (hostile archives and parameters)."""

from __future__ import annotations

import io
import os
import struct
from collections.abc import Generator
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

import pytest
from portability_archive_support import (
    PASSPHRASE,
    REPORT_BYTES,
    build_archive,
    fast_limits,
    file_entry,
    hostile,
    make_meta,
    manifest_bytes,
)

from app.core.settings.portability import PortabilitySettings
from app.domains.portability.archive import (
    ArchiveEncodingError,
    ArchiveError,
    ArchiveFormatError,
    ArchiveLimits,
    ArchiveMember,
    ArchiveReader,
    ArchiveWriter,
    Report,
    decode_value,
    encode_value,
    loads_strict,
)
from app.domains.portability.archive.crypto import new_cipher, open_cipher
from app.domains.portability.archive.encoding import dump_json_document
from app.domains.portability.archive.manifest import check_format_version
from app.domains.portability.archive.tarfmt import BLOCK, build_header, parse_header

ROW = b'{"a":1}\n'
REPORT = ("report.json", REPORT_BYTES)


def code_of(members: list[tuple[str, bytes]], **limits: int) -> str:
    lim = fast_limits(**limits)
    reader = ArchiveReader(io.BytesIO(hostile(members, lim)), PASSPHRASE, lim)
    with pytest.raises(ArchiveError) as info:
        reader.verify()
    return info.value.code


def _report_entry() -> Any:
    return file_entry("report.json", REPORT_BYTES, "report")


# ----- finding 1: object address and kind spoofing -------------------------------------


@pytest.mark.parametrize("kind", ["table", "report", "object"])
def test_object_with_wrong_address_is_rejected_whatever_the_manifest_kind(kind: str) -> None:
    path = "objects/" + "a" * 64
    files = [_report_entry(), file_entry(path, b"evil", kind)]
    members = [REPORT, (path, b"evil"), ("manifest.json", manifest_bytes(files))]
    assert code_of(members) in {"archive_manifest_invalid", "archive_checksum_mismatch"}


def test_kind_must_match_path_and_rows_must_match_kind() -> None:
    wrong_kind = [_report_entry(), file_entry("tables/x.ndjson", ROW, "vectors", 1)]
    members = [REPORT, ("tables/x.ndjson", ROW), ("manifest.json", manifest_bytes(wrong_kind))]
    assert code_of(members) == "archive_manifest_invalid"
    no_rows = [_report_entry(), file_entry("tables/x.ndjson", ROW, "table", None)]
    members = [REPORT, ("tables/x.ndjson", ROW), ("manifest.json", manifest_bytes(no_rows))]
    assert code_of(members) == "archive_checksum_mismatch"
    blob = b"data"
    import hashlib

    path = "objects/" + hashlib.sha256(blob).hexdigest()
    with_rows = [_report_entry(), file_entry(path, blob, "object", rows=3)]
    members = [REPORT, (path, blob), ("manifest.json", manifest_bytes(with_rows))]
    assert code_of(members) == "archive_checksum_mismatch"


# ----- finding 2: trailing newline and control characters in names ---------------------


def test_trailing_newline_name_cannot_duplicate_a_member() -> None:
    files = [
        _report_entry(),
        file_entry("tables/x.ndjson", ROW, "table", 1),
        file_entry("tables/x.ndjson\n", ROW, "table", 1),
    ]
    members = [
        REPORT,
        ("tables/x.ndjson", ROW),
        ("tables/x.ndjson\n", ROW),
        ("manifest.json", manifest_bytes(files)),
    ]
    assert code_of(members) in {"archive_tar_invalid", "archive_bad_path"}


def test_classify_and_version_refuse_trailing_newline() -> None:
    from app.domains.portability.archive import paths

    sha = "ab" * 32
    for bad in ("tables/x.ndjson\n", f"objects/{sha}\n", "vectors/g.ndjson\n", "report.json\n"):
        with pytest.raises(ArchiveError):
            paths.classify_path(bad)
    with pytest.raises(ArchiveFormatError):
        check_format_version("2.0\n")


def _reseal(block: bytearray) -> bytes:
    block[148:156] = b" " * 8
    block[148:156] = f"{sum(block):06o}".encode() + b"\x00 "
    return bytes(block)


def test_tar_header_control_characters_and_nul_tail_and_magic() -> None:
    base = build_header("tables/x.ndjson", 3)
    ctrl = bytearray(base)
    ctrl[15:16] = b"\n"
    with pytest.raises(ArchiveFormatError):
        parse_header(_reseal(ctrl))
    tail = bytearray(base)
    tail[60:63] = b"zzz"  # bytes hidden after the first NUL of the name
    with pytest.raises(ArchiveFormatError):
        parse_header(_reseal(tail))
    for start, value in ((257, b"xxxxx\x00"), (263, b"01")):
        bad = bytearray(base)
        bad[start : start + len(value)] = value
        with pytest.raises(ArchiveFormatError):
            parse_header(_reseal(bad))
    assert len(base) == BLOCK


# ----- finding 3: non finite floats, overflow ------------------------------------------


def test_json_float_overflow_is_rejected_at_parse() -> None:
    for text in (b'{"a":1e999}', b'{"a":-1e999}', b"[1e400]"):
        with pytest.raises(ArchiveFormatError):
            loads_strict(text)
    assert loads_strict(b'{"a":1.5e3}') == {"a": 1500.0}


def test_inf_row_fails_verify() -> None:
    row = b'{"a":1e999}\n'
    files = [_report_entry(), file_entry("tables/x.ndjson", row, "table", 1)]
    members = [REPORT, ("tables/x.ndjson", row), ("manifest.json", manifest_bytes(files))]
    assert code_of(members) == "archive_json_invalid"


def test_decode_overflow_raises_safe_error() -> None:
    with pytest.raises(ArchiveEncodingError):
        decode_value(10**400, "float")
    for text in ("0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"):
        with pytest.raises(ArchiveEncodingError):
            decode_value(text, "datetime")
    assert decode_value(7, "float") == 7.0
    with pytest.raises(ArchiveEncodingError):
        decode_value(float("inf"), "float")


def test_encode_datetime_overflow_raises_safe_error() -> None:
    zone = timezone(timedelta(hours=-5))
    with pytest.raises(ArchiveEncodingError):
        encode_value(datetime(9999, 12, 31, 23, 59, tzinfo=zone))
    assert encode_value(datetime(2026, 1, 1, tzinfo=UTC)).endswith("Z")


# ----- finding 4 and L1: scrypt ceilings -----------------------------------------------


def _header_with(log2n: int, r: int, p: int) -> bytes:
    good = bytearray(build_archive())
    good[21:24] = bytes((log2n, r, p))
    return bytes(good)


def test_scrypt_exponent_beyond_63_is_refused() -> None:
    limits = replace(ArchiveLimits.defaults(), scrypt_n=1024)
    with pytest.raises(ArchiveFormatError):
        open_cipher(io.BytesIO(_header_with(200, 8, 1)), PASSPHRASE, limits)


@pytest.mark.parametrize(
    ("log2n", "r", "p"),
    [(20, 8, 1), (18, 32, 1), (16, 8, 16), (17, 8, 16)],
)
def test_hostile_scrypt_cost_is_refused_before_derivation(
    monkeypatch: pytest.MonkeyPatch, log2n: int, r: int, p: int
) -> None:
    import app.domains.portability.archive.crypto as crypto

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("derivation must not start")

    header_bytes = _header_with(log2n, r, p)
    monkeypatch.setattr(crypto, "_derive_key", boom)
    limits = replace(ArchiveLimits.defaults(), scrypt_n=1024)
    with pytest.raises(ArchiveFormatError) as info:
        open_cipher(io.BytesIO(header_bytes), PASSPHRASE, limits)
    assert info.value.code == "archive_kdf_invalid"


def test_writer_cannot_emit_an_archive_the_reader_refuses() -> None:
    limits = replace(fast_limits(), scrypt_n=2**18, scrypt_max_n=2**17)
    with pytest.raises(ArchiveFormatError):
        new_cipher(PASSPHRASE, limits, codec="gzip")
    for kwargs in ({"scrypt_p": 17}, {"scrypt_r": 64}, {"scrypt_max_cost": 1024 * 8}):
        with pytest.raises(ArchiveFormatError):
            new_cipher(PASSPHRASE, replace(fast_limits(), scrypt_n=2048, **kwargs), codec="gzip")


def test_default_cost_is_within_default_ceilings_and_floor_is_raised() -> None:
    settings = PortabilitySettings()
    assert settings.portability_scrypt_n == 2**17
    assert settings.portability_scrypt_n * settings.portability_scrypt_r * 128 <= (
        settings.portability_scrypt_max_memory_bytes
    )
    with pytest.raises(ValueError):
        PortabilitySettings(portability_scrypt_n=2**13)
    # The default cost really derives and round trips under the default ceilings.
    cipher = new_cipher(PASSPHRASE, ArchiveLimits.defaults(), codec="gzip")
    again = open_cipher(io.BytesIO(cipher.header), PASSPHRASE, ArchiveLimits.defaults())
    assert again.header == cipher.header


# ----- L2: NaN in manifest and report --------------------------------------------------


def test_nan_in_manifest_filters_is_a_safe_error() -> None:
    sink = io.BytesIO()
    meta = make_meta(options={"filters": {"x": float("nan")}})
    with pytest.raises(ArchiveEncodingError):
        with ArchiveWriter(sink, PASSPHRASE, fast_limits()) as writer:
            writer.finish(meta, Report())
    with pytest.raises(ArchiveEncodingError):
        dump_json_document({"a": float("inf")})
    with pytest.raises(ArchiveEncodingError):
        dump_json_document({"a": "\ud800"})  # lone surrogate cannot be UTF-8 encoded
    assert dump_json_document({"a": 1}) == b'{\n  "a": 1\n}'


# ----- L3: concurrent walk and per entry ratio -----------------------------------------


def test_concurrent_walk_on_a_shared_handle_is_refused() -> None:
    lim = fast_limits()
    reader = ArchiveReader(io.BytesIO(build_archive(lim)), PASSPHRASE, lim)
    reader.verify()
    first = cast(Generator[ArchiveMember, None, None], reader.walk())
    next(first)
    with pytest.raises(ArchiveFormatError) as info:
        next(reader.walk())
    assert info.value.code == "archive_walk_active"
    first.close()
    assert [m.path for m in reader.walk()]  # usable again once the first walk ended


def test_per_entry_ratio_catches_a_bomb_diluted_by_an_honest_entry() -> None:
    noise = os.urandom(3 * 1024 * 1024)
    zeros = b"\x00" * (40 * 1024 * 1024)
    import hashlib

    members = [
        REPORT,
        ("objects/" + hashlib.sha256(noise).hexdigest(), noise),
        ("objects/" + hashlib.sha256(zeros).hexdigest(), zeros),
    ]
    # Global ratio is about 14, below the cap of 50, so only the per entry window trips.
    assert code_of(members, max_compression_ratio=50) == "archive_compression_ratio"
    assert struct.calcsize(">B") == 1
