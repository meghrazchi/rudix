"""Organization archive (export and import) limits (1.7.0, R17-02).

Every cap applies when an archive is READ, because the reader treats the file as untrusted
input. Defaults are generous for real workspaces and still bounded.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class PortabilitySettings(BaseModel):
    """Caps and key-derivation cost for organization archives."""

    # Maximum total uncompressed bytes of all entries of one archive (default 50 GiB).
    portability_max_archive_bytes: int = Field(default=50 * 1024**3, ge=1024, le=2**50)
    # Maximum number of archive entries (files, not rows).
    portability_max_entries: int = Field(default=200_000, ge=1, le=10_000_000)
    # Maximum uncompressed bytes of one entry (default 5 GiB).
    portability_max_entry_bytes: int = Field(default=5 * 1024**3, ge=1024, le=2**50)
    # Maximum bytes of one NDJSON row (one line).
    portability_max_row_bytes: int = Field(default=8 * 1024 * 1024, ge=1024, le=2**30)
    # Maximum uncompressed to compressed ratio (compression bomb guard).
    portability_max_compression_ratio: int = Field(default=200, ge=2, le=100_000)
    # scrypt cost parameters: N must be a power of two. The values are stored in the header
    # at write time; the reader refuses values above the *_max caps to bound memory use.
    portability_scrypt_n: int = Field(default=2**17, ge=2**14, le=2**20)
    portability_scrypt_r: int = Field(default=8, ge=1, le=32)
    portability_scrypt_p: int = Field(default=1, ge=1, le=16)
    portability_scrypt_max_n: int = Field(default=2**18, ge=2**10, le=2**22)
    # Reader ceilings on a header's scrypt cost, checked BEFORE any key derivation: memory
    # (128 * N * r bytes, default 256 MiB) and CPU work (N * r * p, default 2**22).
    portability_scrypt_max_memory_bytes: int = Field(default=256 * 1024**2, ge=2**20, le=2**32)
    portability_scrypt_max_cost: int = Field(default=2**22, ge=2**10, le=2**28)
    # Minimum passphrase length when writing an archive.
    portability_min_passphrase_length: int = Field(default=12, ge=8, le=1024)
