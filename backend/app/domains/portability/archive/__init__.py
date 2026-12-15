"""Organization archive library (format 2.x): manifest, row encoding, writer, reader."""

from app.domains.portability.archive.codec import CODEC_GZIP, SUPPORTED_CODECS
from app.domains.portability.archive.encoding import (
    ValueKind,
    decode_row,
    decode_value,
    dumps_row,
    encode_row,
    encode_value,
    iter_ndjson,
    loads_strict,
)
from app.domains.portability.archive.errors import (
    ArchiveAuthError,
    ArchiveEncodingError,
    ArchiveError,
    ArchiveFormatError,
    ArchiveIntegrityError,
    ArchiveLimitError,
    ArchiveUnsafeEntryError,
    ArchiveVersionError,
)
from app.domains.portability.archive.limits import ArchiveLimits
from app.domains.portability.archive.manifest import (
    FORMAT_VERSION,
    EmbeddingInfo,
    FileEntry,
    Manifest,
    ManifestMeta,
    ManifestOptions,
    Report,
    ReportChange,
    ReportExclusion,
    file_list_checksum,
)
from app.domains.portability.archive.reader import ArchiveMember, ArchiveReader
from app.domains.portability.archive.writer import ArchiveWriter

__all__ = [
    "CODEC_GZIP",
    "FORMAT_VERSION",
    "SUPPORTED_CODECS",
    "ArchiveAuthError",
    "ArchiveEncodingError",
    "ArchiveError",
    "ArchiveFormatError",
    "ArchiveIntegrityError",
    "ArchiveLimitError",
    "ArchiveLimits",
    "ArchiveMember",
    "ArchiveReader",
    "ArchiveUnsafeEntryError",
    "ArchiveVersionError",
    "ArchiveWriter",
    "EmbeddingInfo",
    "FileEntry",
    "Manifest",
    "ManifestMeta",
    "ManifestOptions",
    "Report",
    "ReportChange",
    "ReportExclusion",
    "ValueKind",
    "decode_row",
    "decode_value",
    "dumps_row",
    "encode_row",
    "encode_value",
    "file_list_checksum",
    "iter_ndjson",
    "loads_strict",
]
