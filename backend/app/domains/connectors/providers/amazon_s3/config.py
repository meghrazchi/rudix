"""The access key, the bucket, and the settings of a connection, validated.

The key and the bucket it opens are one encrypted credential (``service_account_json``), so the
key can never be pointed at another bucket without signing in again.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

MIME_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
    "json": "application/json",
}
DEFAULT_FILE_TYPES = ("pdf", "docx", "txt")
DEFAULT_MAX_MB = 25
MAX_MB = 100
MAX_KEY_BYTES = 1024

# https://docs.aws.amazon.com/general/latest/gr/s3.html: the regions with an endpoint
# ``s3.<region>.amazonaws.com``. A new AWS region is added here. China and the European
# Sovereign Cloud have other domains and are not supported.
REGIONS = frozenset(
    """
    us-east-1 us-east-2 us-west-1 us-west-2 af-south-1 ap-east-1 ap-east-2 ap-south-1 ap-south-2
    ap-northeast-1 ap-northeast-2 ap-northeast-3 ap-southeast-1 ap-southeast-2 ap-southeast-3
    ap-southeast-4 ap-southeast-5 ap-southeast-6 ap-southeast-7 ca-central-1 ca-west-1
    eu-central-1 eu-central-2 eu-north-1 eu-south-1 eu-south-2 eu-west-1 eu-west-2 eu-west-3
    il-central-1 me-central-1 me-south-1 mx-central-1 sa-east-1 sa-west-1
    us-gov-east-1 us-gov-west-1
    """.split()
)
BUCKET_PATTERN = r"[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]"
KEY_ID_PATTERN = r"[A-Z0-9]{16,128}"
SECRET_PATTERN = r"[!-~]{16,256}"
REGION_PATTERN = r"[a-z]{2}(-[a-z]+)+-[0-9]"
_BUCKET = re.compile(BUCKET_PATTERN)
_IP_ADDRESS = re.compile(r"\d+\.\d+\.\d+\.\d+")
# Names of access points, directory buckets, and tables: other services with other hosts.
_OTHER_KINDS = ("-s3alias", "--ol-s3", ".mrap", "--x-s3", "--table-s3")
_KEY_ID = re.compile(KEY_ID_PATTERN)
_SECRET = re.compile(SECRET_PATTERN)


@dataclass(frozen=True)
class S3Config:
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    region: str
    bucket: str
    prefix: str
    file_types: tuple[str, ...]
    max_bytes: int

    @property
    def host(self) -> str:
        """The certificate of S3 does not cover bucket names with a dot in the host name."""
        regional = f"s3.{self.region}.amazonaws.com"
        return regional if "." in self.bucket else f"{self.bucket}.{regional}"

    @property
    def base_path(self) -> str:
        return f"/{self.bucket}" if "." in self.bucket else ""

    def mime_for(self, name: str) -> str | None:
        """The MIME type of an allowed file name, else None."""
        stem, dot, extension = name.rpartition(".")
        extension = extension.lower()
        if not stem.strip() or not dot or extension not in self.file_types:
            return None
        return MIME_TYPES[extension]

    def fingerprint(self) -> str:
        """Changes when the listing or the choice of files does; holds no part of the key."""
        material = json.dumps(
            [self.region, self.bucket, self.prefix, self.file_types, self.max_bytes]
        )
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def parse_config(credential: dict[str, Any]) -> S3Config:
    account = credential.get("service_account_json")
    if not isinstance(account, dict):
        raise ConnectorAuthError("Amazon S3 is not connected; connect with an access key")
    key_id, secret = _text(account, "access_key_id"), _text(account, "secret_access_key")
    if key_id.startswith("ASIA"):
        raise ConnectorAuthError(
            "This is a temporary AWS access key; connect with the access key of an IAM user"
        )
    if _KEY_ID.fullmatch(key_id) is None or _SECRET.fullmatch(secret) is None:
        raise ConnectorAuthError("The AWS access key is not complete; connect again")
    region, bucket = _text(account, "region"), _text(account, "bucket")
    if region not in REGIONS:
        raise ConnectorPermissionError("The AWS region is not one that Rudix knows")
    if not is_bucket_name(bucket):
        raise ConnectorPermissionError("The bucket name is not a valid Amazon S3 bucket name")
    types = credential.get("file_types") or list(DEFAULT_FILE_TYPES)
    if not isinstance(types, list) or any(str(t).lower() not in MIME_TYPES for t in types):
        raise ConnectorPermissionError("Amazon S3 file types are not valid")
    try:
        megabytes = int(credential.get("max_file_size_mb") or DEFAULT_MAX_MB)
    except (TypeError, ValueError):
        raise ConnectorPermissionError("Amazon S3 maximum file size is not valid") from None
    return S3Config(
        access_key_id=key_id,
        secret_access_key=secret,
        region=region,
        bucket=bucket,
        prefix=_prefix(credential.get("prefix")),
        file_types=tuple(sorted({str(t).lower() for t in types})),
        max_bytes=min(max(megabytes, 1), MAX_MB) * 1024 * 1024,
    )


def is_bucket_name(value: str) -> bool:
    return (
        _BUCKET.fullmatch(value) is not None
        and ".." not in value
        and _IP_ADDRESS.fullmatch(value) is None
        and not value.startswith("xn--")
        and not value.endswith(_OTHER_KINDS)
    )


def has_dot_segment(key: str) -> bool:
    """``.`` or ``..`` as a folder: clients on the way rewrite such a path to another object."""
    return any(part in (".", "..") for part in key.split("/"))


def _text(account: dict[str, Any], name: str) -> str:
    value = account.get(name)
    return value.strip() if isinstance(value, str) else ""


def _prefix(value: object) -> str:
    """A whole folder: without the last slash, ``hr`` would also take ``hr-private/``."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ConnectorPermissionError("The Amazon S3 folder is not valid")
    folder = value.strip().strip("/")
    if not folder:
        return ""
    try:
        size = len(folder.encode())
    except UnicodeEncodeError:
        size = MAX_KEY_BYTES
    if has_dot_segment(folder) or size >= MAX_KEY_BYTES:
        raise ConnectorPermissionError("The Amazon S3 folder is not valid")
    return f"{folder}/"
