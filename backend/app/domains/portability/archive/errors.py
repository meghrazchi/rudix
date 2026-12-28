"""Typed, safe errors of the organization archive library (R17-02).

Messages are fixed strings. They never carry a passphrase, key material, a file name from
the archive, or any row or document content, so they are safe to log and to show to an
operator or an API client.
"""

from __future__ import annotations


class ArchiveError(Exception):
    """Base class. ``code`` is a stable machine readable identifier."""

    default_code = "archive_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code or self.default_code
        self.message = message


class ArchiveFormatError(ArchiveError):
    """Not an organization archive, malformed header, tar, or JSON structure."""

    default_code = "archive_format_invalid"


class ArchiveAuthError(ArchiveError):
    """The passphrase is wrong or the first encrypted chunk was altered."""

    default_code = "archive_decrypt_failed"


class ArchiveIntegrityError(ArchiveError):
    """Tampering, truncation, or a checksum mismatch was detected."""

    default_code = "archive_integrity_failed"


class ArchiveLimitError(ArchiveError):
    """A configured size, count, row, or compression ratio cap was exceeded."""

    default_code = "archive_limit_exceeded"


class ArchiveUnsafeEntryError(ArchiveError):
    """A member with an unsafe path, link, device, or unknown location."""

    default_code = "archive_unsafe_entry"


class ArchiveVersionError(ArchiveError):
    """The format major version is not supported by this build."""

    default_code = "archive_version_unsupported"


class ArchiveEncodingError(ArchiveError):
    """A value cannot be encoded to, or decoded from, the stable row encoding."""

    default_code = "archive_value_invalid"
