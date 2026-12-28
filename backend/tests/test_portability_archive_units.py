"""R17-02: row encoding (seeded random round trips), writer, crypto, codec, path, tar units."""

from __future__ import annotations

import base64
import io
import random
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Any
from uuid import UUID

import pytest
from portability_archive_support import PASSPHRASE, build_archive, fast_limits, make_meta

from app.core.settings.portability import PortabilitySettings
from app.domains.portability.archive import (
    ArchiveEncodingError,
    ArchiveFormatError,
    ArchiveLimitError,
    ArchiveLimits,
    ArchiveWriter,
    Report,
    decode_row,
    decode_value,
    dumps_row,
    encode_row,
    encode_value,
    iter_ndjson,
    loads_strict,
    paths,
)
from app.domains.portability.archive.codec import (
    open_compressor,
    open_decompressor,
    parse_codec_field,
)
from app.domains.portability.archive.crypto import EncryptingSink, new_cipher
from app.domains.portability.archive.errors import ArchiveUnsafeEntryError
from app.domains.portability.archive.manifest import check_format_version
from app.domains.portability.archive.tarfmt import BLOCK, build_header, parse_header

SEEDS = list(range(25))


class Color(Enum):
    RED = "red"
    ONE = 1


class StrColor(StrEnum):
    BLUE = "blue"


# ----- row encoding ----------------------------------------------------------------------


def _random_value(rng: random.Random) -> tuple[Any, str]:
    pick = rng.randrange(9)
    if pick == 0:
        return UUID(int=rng.getrandbits(128)), "uuid"
    if pick == 1:
        tz = timezone(timedelta(minutes=rng.randrange(-720, 721)))
        stamp = datetime(2000, 1, 1, tzinfo=tz) + timedelta(microseconds=rng.randrange(10**15))
        return stamp, "datetime"
    if pick == 2:
        return date(2000, 1, 1) + timedelta(days=rng.randrange(20000)), "date"
    if pick == 3:
        return time(
            rng.randrange(24), rng.randrange(60), rng.randrange(60), rng.randrange(10**6)
        ), "time"
    if pick == 4:
        return Decimal(rng.randrange(-(10**12), 10**12)).scaleb(-rng.randrange(0, 8)), "decimal"
    if pick == 5:
        return rng.randbytes(rng.randrange(0, 64)), "bytes"
    if pick == 6:
        return rng.randrange(-(2**70), 2**70), "int"
    if pick == 7:
        return rng.uniform(-1e12, 1e12), "float"
    text = "".join(rng.choice("aé中\U0001f600 \"'\\\n\x00z") for _ in range(rng.randrange(20)))
    return text, "str"


@pytest.mark.parametrize("seed", SEEDS)
def test_seeded_row_round_trip(seed: int) -> None:
    rng = random.Random(seed)
    row: dict[str, Any] = {}
    kinds: dict[str, Any] = {}
    for index in range(rng.randrange(1, 12)):
        value, kind = _random_value(rng)
        row[f"c{index}"] = value
        kinds[f"c{index}"] = kind
    row["flag"], kinds["flag"] = rng.random() < 0.5, "bool"
    row["nothing"], kinds["nothing"] = None, "uuid"
    row["doc"], kinds["doc"] = {"b": [1, {"z": "é"}], "a": None}, "json"

    line = dumps_row(row)
    assert line.endswith(b"\n") and b"\n" not in line[:-1]
    shuffled = dict(reversed(list(row.items())))
    assert dumps_row(shuffled) == line  # deterministic key order
    (parsed,) = list(iter_ndjson(io.BytesIO(line), 1 << 20))
    decoded = decode_row(parsed, kinds)
    for name, original in row.items():
        got = decoded[name]
        if isinstance(original, datetime):
            assert got == original.astimezone(UTC) and got.tzinfo is not None
        elif isinstance(original, Decimal):
            assert got == original
        else:
            assert got == original


def test_encode_specific_forms() -> None:
    naive = datetime(2026, 1, 2, 3, 4, 5)
    assert encode_value(naive) == "2026-01-02T03:04:05.000000Z"
    assert encode_value(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=2)))) == (
        "2026-01-02T01:04:05.000000Z"
    )
    assert encode_value(Decimal("1E+3")) == "1000"
    assert encode_value(b"\x00\xff") == base64.b64encode(b"\x00\xff").decode()
    assert encode_value(bytearray(b"a")) == "YQ==" and encode_value(memoryview(b"a")) == "YQ=="
    assert encode_value(Color.RED) == "red" and encode_value(Color.ONE) == 1
    assert encode_value(StrColor.BLUE) == "blue"
    assert encode_value(True) is True and encode_value(None) is None
    assert encode_value((1, UUID(int=1))) == [1, "00000000-0000-0000-0000-000000000001"]
    assert encode_row({"b": 1, "a": {"y": date(2020, 1, 1)}}) == {
        "b": 1,
        "a": {"y": "2020-01-01"},
    }


@pytest.mark.parametrize(
    "bad",
    [float("nan"), float("inf"), Decimal("NaN"), Decimal("Infinity"), {1: 2}, object(), {"a": {1}}],
)
def test_encode_rejects(bad: Any) -> None:
    with pytest.raises(ArchiveEncodingError):
        encode_value(bad)
    with pytest.raises(ArchiveEncodingError):
        dumps_row({"c": bad})


def test_encode_row_rejects_non_string_key_and_bad_text() -> None:
    with pytest.raises(ArchiveEncodingError):
        encode_row({1: "a"})  # type: ignore[dict-item]
    with pytest.raises(ArchiveEncodingError):
        dumps_row({"c": "\ud800"})  # lone surrogate cannot be UTF-8


def test_decode_value_kinds_and_errors() -> None:
    assert decode_value(None, "uuid") is None
    assert decode_value(3, "float") == 3.0 and decode_value("x", "str") == "x"
    assert decode_value({"a": 1}, "json") == {"a": 1}
    assert decode_value(1, "int") == 1 and decode_value(True, "bool") is True
    assert decode_value("2026-01-02", "date") == date(2026, 1, 2)
    assert decode_value("01:02:03", "time") == time(1, 2, 3)
    assert decode_value("5.50", "decimal") == Decimal("5.50")
    assert decode_value("YQ==", "bytes") == b"a"
    assert decode_value("2026-01-02T03:04:05+02:00", "datetime") == datetime(
        2026, 1, 2, 1, 4, 5, tzinfo=UTC
    )
    bad: list[tuple[Any, str]] = [
        (1, "str"), (True, "int"), ("1", "int"), (True, "float"), ("1", "float"), (1, "bool"),
        (1, "uuid"), ("nope", "uuid"), ("2026-01-02T03:04:05", "datetime"), ("x", "datetime"),
        ("x", "date"), ("x", "time"), ("x", "decimal"), ("NaN", "decimal"), ("!!", "bytes"),
        (5, "bytes"),
    ]  # fmt: skip
    for value, kind in bad:
        with pytest.raises(ArchiveEncodingError) as info:
            decode_value(value, kind)  # type: ignore[arg-type]
        assert str(value) not in str(info.value) or str(value) in {"1", "True", "5"}
    with pytest.raises(ArchiveEncodingError):
        decode_value("x", "mystery")  # type: ignore[arg-type]
    assert decode_row({"a": "x", "b": [1]}, {"a": "str"}) == {"a": "x", "b": [1]}


def test_loads_strict_rejections() -> None:
    assert loads_strict(b'{"a":[1,2.5,"x"]}') == {"a": [1, 2.5, "x"]}
    for raw in (b"NaN", b"Infinity", b"-Infinity", b'{"a":1,"a":2}', b"\xff", b"{", b"[" * 100000):
        with pytest.raises(ArchiveFormatError):
            loads_strict(raw)
    with pytest.raises(ArchiveFormatError):
        loads_strict(b"1" * 5000)  # beyond the integer digit limit


def test_iter_ndjson_edge_cases() -> None:
    assert list(iter_ndjson(io.BytesIO(b""), 100)) == []
    assert list(iter_ndjson(io.BytesIO(b'{"a":1}\n{"b":2}\n'), 100)) == [{"a": 1}, {"b": 2}]
    for raw in (b'{"a":1}', b"\n", b"[1]\n", b'{"a":1}\n\n'):
        with pytest.raises(ArchiveFormatError):
            list(iter_ndjson(io.BytesIO(raw), 100))
    for raw in (b'{"a":"' + b"x" * 200 + b'"}\n', b"x" * 300, b'{"a":"' + b"x" * 90 + b'"}\n'):
        with pytest.raises(ArchiveLimitError):
            list(iter_ndjson(io.BytesIO(raw), 50 if len(raw) < 120 else 100))


# ----- writer ----------------------------------------------------------------------------


def _writer(sink: io.BytesIO | None = None, **limits: int) -> ArchiveWriter:
    return ArchiveWriter(sink or io.BytesIO(), PASSPHRASE, fast_limits(**limits))


def test_writer_guards() -> None:
    with _writer() as writer:
        with pytest.raises(ArchiveFormatError) as info:
            _ = writer.result
        assert info.value.code == "archive_not_finished"
        writer.add_table("t", [{"a": 1}])
        with pytest.raises(ArchiveFormatError) as dup:
            writer.add_table("t", [])
        assert dup.value.code == "archive_duplicate_entry"
        sha = writer.add_object([b"ab", b"c"])
        assert writer.has_object(sha) and not writer.has_object("0" * 64)
        assert writer.add_object([b"abc"]) == sha
        writer.finish(make_meta(), Report())
        assert writer.result.plaintext_bytes > 0 and len(writer.result.sha256) == 64
        with pytest.raises(ArchiveFormatError) as closed:
            writer.add_table("u", [])
        assert closed.value.code == "archive_writer_closed"
    with _writer() as writer2:
        pass
    with pytest.raises(ArchiveFormatError):
        writer2.add_table("u", [])


def test_writer_limits() -> None:
    with _writer(max_row_bytes=1024) as writer:
        with pytest.raises(ArchiveLimitError) as row:
            writer.add_table("t", [{"a": "x" * 2000}])
        assert row.value.code == "archive_row_too_large"
    with _writer(max_entry_bytes=1024) as writer:
        with pytest.raises(ArchiveLimitError) as big:
            writer.add_object([b"x" * 2000])
        assert big.value.code == "archive_entry_too_big"
    with _writer(max_entries=3) as writer:
        writer.add_table("a", [])
        with pytest.raises(ArchiveLimitError) as many:
            writer.add_table("b", [])
        assert many.value.code == "archive_too_many_entries"


def test_writer_bad_names_and_codec_and_passphrase() -> None:
    with _writer() as writer:
        for call in (
            lambda: writer.add_table("Bad-Name", []),
            lambda: writer.add_vectors("../x", []),
        ):
            with pytest.raises(ArchiveUnsafeEntryError):
                call()
    with pytest.raises(ArchiveFormatError) as codec:
        ArchiveWriter(io.BytesIO(), PASSPHRASE, fast_limits(), codec="zstd")
    assert codec.value.code == "archive_unknown_codec"
    with pytest.raises(ArchiveFormatError) as short:
        ArchiveWriter(io.BytesIO(), "tiny!", fast_limits())
    assert short.value.code == "archive_passphrase_too_short"
    assert "tiny" not in str(short.value)


def test_archive_does_not_contain_plaintext_markers() -> None:
    data = build_archive(tables={"documents": [{"id": "SECRET-MARKER-123"}]})
    assert b"SECRET-MARKER" not in data and b"documents" not in data


# ----- crypto, codec, paths, tar ---------------------------------------------------------


def test_cipher_parameter_validation() -> None:
    limits = fast_limits()
    with pytest.raises(ArchiveFormatError):
        new_cipher(PASSPHRASE, limits, codec="gzip", chunk_size=0)
    with pytest.raises(ArchiveFormatError) as kdf:
        new_cipher(PASSPHRASE, replace(limits, scrypt_n=1500), codec="gzip")
    assert kdf.value.code == "archive_kdf_invalid"
    cipher = new_cipher(PASSPHRASE, limits, codec="gzip")
    assert PASSPHRASE not in repr(cipher) and "gzip" in repr(cipher)


def test_encrypting_sink_behaviour() -> None:
    sink = io.BytesIO()
    enc = EncryptingSink(sink, new_cipher(PASSPHRASE, fast_limits(), codec="gzip", chunk_size=16))
    assert enc.writable() and enc.flush() is None
    assert enc.write(memoryview(b"x" * 40)) == 40
    first = enc.finish()
    assert enc.finish() == first and first.plaintext_bytes == 40
    with pytest.raises(ValueError, match="finished"):
        enc.write(b"y")


def test_codec_helpers() -> None:
    assert parse_codec_field(b"gzip\x00\x00\x00\x00") == "gzip"
    for raw in (b"zstd\x00\x00\x00\x00", b"\xff\x00\x00\x00\x00\x00\x00\x00"):
        with pytest.raises(ArchiveFormatError):
            parse_codec_field(raw)
    sink = io.BytesIO()
    comp = open_compressor("gzip", sink)
    comp.write(b"hello")
    comp.close()
    assert open_decompressor("gzip", io.BytesIO(sink.getvalue())).read() == b"hello"
    with pytest.raises(ArchiveFormatError):
        open_compressor("lz4", sink)
    with pytest.raises(ArchiveFormatError):
        open_decompressor("lz4", sink)


def test_path_classification() -> None:
    sha = "ab" * 32
    assert paths.table_path("documents") == "tables/documents.ndjson"
    assert paths.object_path(sha) == f"objects/{sha}"
    assert paths.vectors_path("gen_1") == "vectors/gen_1.ndjson"
    assert paths.classify_path("manifest.json") == ("manifest", "")
    assert paths.classify_path("report.json") == ("report", "")
    assert paths.classify_path("graph/nodes.ndjson")[0] == "graph_nodes"
    assert paths.classify_path("graph/relationships.ndjson")[0] == "graph_relationships"
    assert paths.classify_path(f"objects/{sha}") == ("object", sha)
    for bad in ("", "/a", "a/../b", "./a", "a//b", "a\\b", "a\x00b", "tables/../x", "x.json"):
        with pytest.raises(ArchiveUnsafeEntryError):
            paths.classify_path(bad)


def test_tar_header_errors() -> None:
    block = build_header("tables/t.ndjson", 7)
    parsed = parse_header(block)
    assert parsed is not None and parsed.name == "tables/t.ndjson" and parsed.size == 7
    assert parse_header(b"\x00" * BLOCK) is None
    with pytest.raises(ArchiveFormatError):
        build_header("n" * 101, 1)
    with pytest.raises(ArchiveFormatError):
        build_header("a", -1)
    with pytest.raises(ArchiveFormatError):
        build_header("café", 1)  # not ascii
    with pytest.raises(ArchiveFormatError):
        parse_header(block[:100])
    broken = bytearray(block)
    broken[0] ^= 1
    with pytest.raises(ArchiveFormatError):
        parse_header(bytes(broken))
    nonoctal = bytearray(block)
    nonoctal[148:156] = b"zzzzzz\x00 "
    with pytest.raises(ArchiveFormatError):
        parse_header(bytes(nonoctal))
    linked = bytearray(block)
    linked[157:160] = b"abc"
    linked[148:156] = b" " * 8
    linked[148:156] = f"{sum(linked):06o}".encode() + b"\x00 "
    with pytest.raises(ArchiveUnsafeEntryError):
        parse_header(bytes(linked))
    nonascii = bytearray(block)
    nonascii[0:1] = b"\xc3"
    nonascii[148:156] = b" " * 8
    nonascii[148:156] = f"{sum(nonascii):06o}".encode() + b"\x00 "
    with pytest.raises(ArchiveFormatError):
        parse_header(bytes(nonascii))


def test_format_version_and_limits_and_settings() -> None:
    assert check_format_version("2.9") == (2, 9)
    for bad, exc in (("x", ArchiveFormatError), ("3.0", Exception), ("1.0", Exception)):
        with pytest.raises(exc):
            check_format_version(bad)
    limits = ArchiveLimits.from_settings(PortabilitySettings(portability_max_entries=7))
    assert limits.max_entries == 7 and ArchiveLimits.defaults().max_compression_ratio == 200


def test_settings_load_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings

    monkeypatch.setenv("PORTABILITY_MAX_ENTRIES", "321")
    monkeypatch.setenv("PORTABILITY_MAX_COMPRESSION_RATIO", "33")
    loaded = Settings(_env_file=None)  # type: ignore[call-arg]
    assert loaded.portability_max_entries == 321
    assert ArchiveLimits.from_settings(loaded).max_compression_ratio == 33
