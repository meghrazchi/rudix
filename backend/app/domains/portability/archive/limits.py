"""Caps applied by the archive reader and writer, taken from settings."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.settings.portability import PortabilitySettings


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    """Immutable view of the ``PORTABILITY_*`` settings."""

    max_archive_bytes: int
    max_entries: int
    max_entry_bytes: int
    max_row_bytes: int
    max_compression_ratio: int
    scrypt_n: int
    scrypt_r: int
    scrypt_p: int
    scrypt_max_n: int
    scrypt_max_memory_bytes: int
    scrypt_max_cost: int
    min_passphrase_length: int

    @classmethod
    def from_settings(cls, source: PortabilitySettings) -> ArchiveLimits:
        return cls(
            max_archive_bytes=source.portability_max_archive_bytes,
            max_entries=source.portability_max_entries,
            max_entry_bytes=source.portability_max_entry_bytes,
            max_row_bytes=source.portability_max_row_bytes,
            max_compression_ratio=source.portability_max_compression_ratio,
            scrypt_n=source.portability_scrypt_n,
            scrypt_r=source.portability_scrypt_r,
            scrypt_p=source.portability_scrypt_p,
            scrypt_max_n=source.portability_scrypt_max_n,
            scrypt_max_memory_bytes=source.portability_scrypt_max_memory_bytes,
            scrypt_max_cost=source.portability_scrypt_max_cost,
            min_passphrase_length=source.portability_min_passphrase_length,
        )

    @classmethod
    def defaults(cls) -> ArchiveLimits:
        return cls.from_settings(PortabilitySettings())
