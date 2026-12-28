"""Organization archive (export and import) limits (1.7.0, R17-02).

Every cap applies when an archive is READ, because the reader treats the file as untrusted
input. Defaults are generous for real workspaces and still bounded.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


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

    # R17-03: Celery queue of export and import jobs (consumed by the ingest worker pool).
    celery_queue_portability: str = Field(default="portability", min_length=1, max_length=64)
    # R17-03: job storage, retention, and concurrency. Archives live under one private prefix of
    # the storage bucket (never public URLs) and are served only through the backend.
    portability_archive_prefix: str = Field(
        default="portability", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$"
    )
    # How long a finished archive or an uploaded import file is kept (F186 used 7 days).
    portability_archive_expiry_days: int = Field(default=7, ge=1, le=365)
    # Beat interval of the retention task that deletes expired archives and uploads.
    portability_retention_interval_seconds: int = Field(default=3600, ge=60, le=86400)
    portability_retention_batch_size: int = Field(default=100, ge=1, le=1000)
    # Jobs running at once across the instance (worker pool concurrency); one per organization.
    portability_max_concurrent_jobs: int = Field(default=2, ge=1, le=64)
    # A queued or running job not updated for this long no longer blocks its organization.
    portability_job_stale_seconds: int = Field(default=6 * 3600, ge=300, le=7 * 86400)
    # Size of one chunk streamed to the client by the download helper.
    portability_download_chunk_bytes: int = Field(default=1024 * 1024, ge=4096, le=64 * 1024**2)
    # Largest accepted upload of an archive to import (default 50 GiB, as the archive cap).
    portability_max_upload_bytes: int = Field(default=50 * 1024**3, ge=1024, le=2**50)
    # R17-04: how long the sealed passphrase of a queued export job stays valid.
    portability_passphrase_envelope_seconds: int = Field(default=3600, ge=60, le=86400)
    # R17-04: rows per keyset batch of the relational export.
    portability_export_batch_size: int = Field(default=1000, ge=10, le=100_000)

    # R17-06: largest part of one resumable upload request, and the largest stored object the
    # validation reads into memory for the malware scan (bigger ones are reported unscanned).
    portability_upload_max_chunk_bytes: int = Field(default=64 * 1024**2, ge=4096, le=512 * 1024**2)
    portability_scan_max_object_bytes: int = Field(default=256 * 1024**2, ge=1024, le=2**31)
    # R17-06: smallest part of a resumable upload (the last part may be smaller) and the most
    # parts one upload may have; they bound the number of stored objects per upload.
    portability_upload_min_part_bytes: int = Field(default=1024**2, ge=1, le=512 * 1024**2)
    portability_upload_max_parts: int = Field(default=10_000, ge=1, le=1_000_000)
    # R17-06: size cap of the identity preview list in the import plan.
    portability_plan_sample_size: int = Field(default=200, ge=0, le=5000)

    # R17-09: the owner import API is off by default (the operator CLI always works); the
    # full export is gated by the F159 flag ``organization_full_export``.
    org_import_api_enabled: bool = False
    feature_enable_organization_full_export: bool = False
    # R17-09: export requests (and import uploads) per organization per rate-limit window.
    rate_limit_portability_requests: int = Field(default=3, ge=1, le=1000)
    # R17-09: upload chunk requests per organization per window (a large archive has many).
    rate_limit_portability_chunk_requests: int = Field(default=600, ge=1, le=100_000)

    @field_validator("portability_archive_prefix")
    @classmethod
    def _validate_archive_prefix(cls, value: str) -> str:
        if any(part in {"", ".", ".."} for part in value.split("/")):
            raise ValueError("PORTABILITY_ARCHIVE_PREFIX must not contain '.' or '..' segments")
        return value

    @field_validator("celery_queue_portability")
    @classmethod
    def _validate_portability_queue(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or not cleaned.replace(".", "").replace("-", "").replace("_", "").isalnum():
            raise ValueError(
                "CELERY_QUEUE_PORTABILITY may contain only letters, numbers, '.', '-', '_'"
            )
        return cleaned
