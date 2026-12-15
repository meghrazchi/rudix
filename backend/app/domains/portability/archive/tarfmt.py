"""Minimal, strict ustar reader and writer pieces (R17-02).

Only regular files are understood. Links, devices, directories, pax and GNU extension
headers, long names, and prefixes are refused instead of interpreted, which removes the
usual tar attack surface. Sizes above 8 GiB use the GNU base-256 field.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from app.domains.portability.archive.errors import ArchiveFormatError, ArchiveUnsafeEntryError

BLOCK: Final[int] = 512
_REGULAR: Final[tuple[bytes, bytes]] = (b"0", b"\x00")


@dataclass(frozen=True, slots=True)
class TarHeader:
    name: str
    size: int


def padding(size: int) -> int:
    return (-size) % BLOCK


def build_header(name: str, size: int) -> bytes:
    raw = name.encode("ascii", errors="replace")
    if len(raw) > 100 or size < 0 or "?" in name or not name.isascii():
        raise ArchiveFormatError("member name or size not representable")
    block = bytearray(BLOCK)
    block[0 : len(raw)] = raw
    block[100:108] = b"0000644\x00"
    block[108:116] = b"0000000\x00"
    block[116:124] = b"0000000\x00"
    if size < 8**11:
        block[124:136] = f"{size:011o}".encode("ascii") + b"\x00"
    else:
        block[124:136] = b"\x80" + size.to_bytes(11, "big")
    block[136:148] = b"00000000000\x00"
    block[148:156] = b" " * 8
    block[156:157] = b"0"
    block[257:263] = b"ustar\x00"
    block[263:265] = b"00"
    block[148:156] = f"{sum(block):06o}".encode("ascii") + b"\x00 "
    return bytes(block)


def _octal(field: bytes) -> int:
    text = field.strip(b"\x00 ")
    if not text or any(c not in b"01234567" for c in text):
        raise ArchiveFormatError("malformed tar header", code="archive_tar_invalid")
    return int(text, 8)


def parse_header(block: bytes) -> TarHeader | None:
    """Parse one 512 byte header; ``None`` for an all-zero (end marker) block."""
    if len(block) != BLOCK:
        raise ArchiveFormatError("malformed tar header", code="archive_tar_invalid")
    if not any(block):
        return None
    scratch = bytearray(block)
    scratch[148:156] = b" " * 8
    if _octal(block[148:156]) != sum(scratch):
        raise ArchiveFormatError("tar header checksum mismatch", code="archive_tar_invalid")
    if block[156:157] not in _REGULAR:
        raise ArchiveUnsafeEntryError(
            "archive contains a non-regular member", code="archive_unsafe_entry"
        )
    if block[257:263] != b"ustar\x00" or block[263:265] != b"00":
        raise ArchiveFormatError("unsupported tar header format", code="archive_tar_invalid")
    if any(block[157:257]) or any(block[345:500]):
        raise ArchiveUnsafeEntryError(
            "archive member uses an unsupported header field", code="archive_unsafe_entry"
        )
    name_field = block[0:100]
    raw_name, _, tail = name_field.partition(b"\x00")
    if any(tail) or any(c < 0x20 or c >= 0x7F for c in raw_name):
        raise ArchiveFormatError("malformed tar header", code="archive_tar_invalid")
    name = raw_name.decode("ascii")
    size = int.from_bytes(block[125:136], "big") if block[124] & 0x80 else _octal(block[124:136])
    return TarHeader(name=name, size=size)
