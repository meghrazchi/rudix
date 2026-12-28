"""Compression codecs. Only gzip (standard library) is supported today.

The codec is named in the encrypted stream header, so another codec can be added later
without a format change. An unknown codec is refused with a safe error.
"""

from __future__ import annotations

import gzip
from typing import BinaryIO, Final, cast

from app.domains.portability.archive.errors import ArchiveFormatError

CODEC_GZIP: Final[str] = "gzip"
SUPPORTED_CODECS: Final[frozenset[str]] = frozenset({CODEC_GZIP})
CODEC_FIELD_BYTES: Final[int] = 8


def encode_codec_field(codec: str) -> bytes:
    if codec not in SUPPORTED_CODECS:
        raise ArchiveFormatError("unsupported compression codec", code="archive_unknown_codec")
    return codec.encode("ascii").ljust(CODEC_FIELD_BYTES, b"\x00")


def parse_codec_field(raw: bytes) -> str:
    try:
        codec = raw.rstrip(b"\x00").decode("ascii")
    except UnicodeDecodeError as exc:
        raise ArchiveFormatError(
            "unsupported compression codec", code="archive_unknown_codec"
        ) from exc
    if codec not in SUPPORTED_CODECS:
        raise ArchiveFormatError("unsupported compression codec", code="archive_unknown_codec")
    return codec


def open_compressor(codec: str, sink: BinaryIO) -> BinaryIO:
    """Wrap ``sink`` in a deterministic (mtime 0) compressor. Closing keeps ``sink`` open."""
    encode_codec_field(codec)
    return cast(
        BinaryIO, gzip.GzipFile(fileobj=sink, mode="wb", mtime=0, compresslevel=6, filename="")
    )


def open_decompressor(codec: str, source: BinaryIO) -> BinaryIO:
    """Wrap ``source`` in a streaming decompressor."""
    encode_codec_field(codec)
    return cast(BinaryIO, gzip.GzipFile(fileobj=source, mode="rb"))
