"""Passphrase-encrypted chunked stream for organization archives (magic ``RUDIXOA1``).

Same chunk construction as the backup stream (``app/ops/backup/crypto.py``): AES-256-GCM,
per-chunk nonce from a random base nonce and the chunk counter, additional data binding the
header, the position, and a final flag. A file always ends with an authenticated final chunk
(shorter than a full chunk, possibly empty), so truncation on a chunk boundary is detected.

Header (all big endian)::

    magic "RUDIXOA1" (8) | version (1) | chunk size (4) | codec (8, ascii, NUL padded)
    | log2(scrypt N) (1) | scrypt r (1) | scrypt p (1) | salt (16) | base nonce (12)

The key is ``scrypt(NFKC(passphrase), salt)``. The scrypt parameters live in the header so
an archive stays readable after the default cost changes; the reader refuses parameters
above the configured memory and CPU ceilings (checked before any derivation, and also when
writing, so a writer never emits an archive its own reader refuses).
The passphrase and the derived key never appear in an error or a repr.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
import unicodedata
from dataclasses import dataclass
from typing import BinaryIO, Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from app.domains.portability.archive.codec import (
    CODEC_FIELD_BYTES,
    encode_codec_field,
    parse_codec_field,
)
from app.domains.portability.archive.errors import (
    ArchiveAuthError,
    ArchiveFormatError,
    ArchiveIntegrityError,
)
from app.domains.portability.archive.limits import ArchiveLimits
from app.ops.backup.crypto import (
    DEFAULT_CHUNK_SIZE,
    KEY_BYTES,
    MAX_CHUNK_SIZE,
    NONCE_BYTES,
    TAG_BYTES,
    BackupKey,
    chunk_aad,
    chunk_nonce,
    read_exact,
)

MAGIC: Final[bytes] = b"RUDIXOA1"
STREAM_VERSION: Final[int] = 1
SALT_BYTES: Final[int] = 16
_HEADER = struct.Struct(f">8sBI{CODEC_FIELD_BYTES}sBBB{SALT_BYTES}s{NONCE_BYTES}s")
HEADER_BYTES: Final[int] = _HEADER.size
MAX_SCRYPT_R: Final[int] = 32
MAX_SCRYPT_P: Final[int] = 16
MIN_SCRYPT_LOG2N: Final[int] = 10


@dataclass(frozen=True, slots=True)
class ArchiveCipher:
    """Parsed header plus the derived key. ``repr`` hides everything secret."""

    header: bytes
    chunk_size: int
    codec: str
    base_nonce: bytes
    key: BackupKey

    def __repr__(self) -> str:
        return f"ArchiveCipher(codec={self.codec}, chunk_size={self.chunk_size})"


@dataclass(frozen=True, slots=True)
class StreamResult:
    plaintext_bytes: int
    ciphertext_bytes: int
    sha256: str  # hex digest of the whole ciphertext


def _derive_key(passphrase: str, salt: bytes, n: int, r: int, p: int) -> BackupKey:
    material = Scrypt(salt=salt, length=KEY_BYTES, n=n, r=r, p=p).derive(
        unicodedata.normalize("NFKC", passphrase).encode("utf-8")
    )
    return BackupKey(material)


def _check_kdf(n: int, r: int, p: int, limits: ArchiveLimits) -> None:
    """Refuse scrypt parameters outside the configured ceilings (before any derivation)."""
    if (
        n < 1 << MIN_SCRYPT_LOG2N
        or n & (n - 1)
        or n > limits.scrypt_max_n
        or not (1 <= r <= MAX_SCRYPT_R and 1 <= p <= MAX_SCRYPT_P)
        or 128 * n * r > limits.scrypt_max_memory_bytes
        or n * r * p > limits.scrypt_max_cost
    ):
        raise ArchiveFormatError("key derivation parameters refused", code="archive_kdf_invalid")


def new_cipher(
    passphrase: str, limits: ArchiveLimits, *, codec: str, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> ArchiveCipher:
    """Draw a fresh salt and nonce and derive the key for a new archive."""
    if len(passphrase) < limits.min_passphrase_length:
        raise ArchiveFormatError("passphrase is too short", code="archive_passphrase_too_short")
    if not 1 <= chunk_size <= MAX_CHUNK_SIZE:
        raise ArchiveFormatError("chunk size out of range")
    n, r, p = limits.scrypt_n, limits.scrypt_r, limits.scrypt_p
    _check_kdf(n, r, p, limits)
    salt, nonce = os.urandom(SALT_BYTES), os.urandom(NONCE_BYTES)
    header = _HEADER.pack(
        MAGIC,
        STREAM_VERSION,
        chunk_size,
        encode_codec_field(codec),
        n.bit_length() - 1,
        r,
        p,
        salt,
        nonce,
    )
    return ArchiveCipher(header, chunk_size, codec, nonce, _derive_key(passphrase, salt, n, r, p))


def open_cipher(src: BinaryIO, passphrase: str, limits: ArchiveLimits) -> ArchiveCipher:
    """Read and validate the header at the current position, then derive the key."""
    header = read_exact(src, HEADER_BYTES)
    if len(header) < HEADER_BYTES:
        raise ArchiveFormatError("not an organization archive", code="archive_not_an_archive")
    magic, version, chunk_size, codec_raw, log2n, r, p, salt, nonce = _HEADER.unpack(header)
    if magic != MAGIC:
        raise ArchiveFormatError("not an organization archive", code="archive_not_an_archive")
    if version != STREAM_VERSION:
        raise ArchiveFormatError(
            "unsupported archive stream version", code="archive_stream_version"
        )
    if not 1 <= chunk_size <= MAX_CHUNK_SIZE:
        raise ArchiveFormatError("chunk size out of range")
    codec = parse_codec_field(codec_raw)
    if log2n >= 63:
        raise ArchiveFormatError("key derivation parameters refused", code="archive_kdf_invalid")
    n = 1 << log2n
    _check_kdf(n, r, p, limits)
    return ArchiveCipher(header, chunk_size, codec, nonce, _derive_key(passphrase, salt, n, r, p))


class EncryptingSink:
    """Write-only file-like that encrypts what it receives into ``dst`` chunk by chunk.

    Memory stays at about one chunk. ``finish()`` seals the final chunk; a sink that is
    abandoned without it leaves a file that fails authentication (truncated).
    """

    def __init__(self, dst: BinaryIO, cipher: ArchiveCipher) -> None:
        self._dst = dst
        self._cipher = cipher
        self._aead = cipher.key.aead()
        self._buf = bytearray()
        self._counter = 0
        self._plain = 0
        self._cipher_total = len(cipher.header)
        self._digest = hashlib.sha256(cipher.header)
        self._finished = False
        dst.write(cipher.header)

    def writable(self) -> bool:
        return True

    def flush(self) -> None:
        return None

    def write(self, data: bytes | bytearray | memoryview) -> int:
        if self._finished:
            raise ValueError("write to a finished archive stream")
        self._buf += data
        size = self._cipher.chunk_size
        while len(self._buf) >= size:
            self._seal(bytes(self._buf[:size]), final=False)
            del self._buf[:size]
        return len(data)

    def _seal(self, data: bytes, *, final: bool) -> None:
        nonce = chunk_nonce(self._cipher.base_nonce, self._counter)
        aad = chunk_aad(self._cipher.header, self._counter, final)
        sealed = self._aead.encrypt(nonce, data, aad)
        self._dst.write(sealed)
        self._digest.update(sealed)
        self._cipher_total += len(sealed)
        self._plain += len(data)
        self._counter += 1

    def finish(self) -> StreamResult:
        if not self._finished:
            self._seal(bytes(self._buf), final=True)
            self._buf.clear()
            self._finished = True
        return StreamResult(self._plain, self._cipher_total, self._digest.hexdigest())


class DecryptingStream(io.RawIOBase):
    """Read-only file-like returning authenticated plaintext, chunk by chunk.

    A chunk is released only after its tag verified. The stream raises when the final
    chunk is missing (truncation), when a chunk fails authentication, or when bytes follow
    the final chunk. ``bytes_out`` counts plaintext handed out (the compressed size).
    """

    def __init__(self, src: BinaryIO, cipher: ArchiveCipher) -> None:
        super().__init__()
        header = read_exact(src, HEADER_BYTES)
        if header != cipher.header:
            raise ArchiveIntegrityError("archive header changed", code="archive_changed")
        self._src = src
        self._cipher = cipher
        self._aead = cipher.key.aead()
        self._buf = b""
        self._pos = 0
        self._counter = 0
        self._done = False
        self.bytes_out = 0

    def readable(self) -> bool:
        return True

    def _next_chunk(self) -> None:
        size = self._cipher.chunk_size + TAG_BYTES
        sealed = read_exact(self._src, size)
        if len(sealed) < TAG_BYTES:
            raise ArchiveIntegrityError(
                "archive is truncated: final chunk missing", code="archive_truncated"
            )
        final = len(sealed) < size
        nonce = chunk_nonce(self._cipher.base_nonce, self._counter)
        aad = chunk_aad(self._cipher.header, self._counter, final)
        try:
            self._buf = self._aead.decrypt(nonce, sealed, aad)
        except InvalidTag as exc:
            if self._counter == 0:
                raise ArchiveAuthError("wrong passphrase or damaged archive") from exc
            raise ArchiveIntegrityError("archive failed authentication") from exc
        self._pos = 0
        self._counter += 1
        # A short read only happens at end of input, so nothing can follow a final chunk.
        self._done = final

    def readinto(self, b: bytearray | memoryview) -> int:  # type: ignore[override]
        while self._pos >= len(self._buf):
            if self._done:
                return 0
            self._next_chunk()
        count = min(len(b), len(self._buf) - self._pos)
        b[:count] = self._buf[self._pos : self._pos + count]
        self._pos += count
        self.bytes_out += count
        return count
