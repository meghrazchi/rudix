"""AWS Signature Version 4 for a GET request to S3, as a pure function.

https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html
Only the signature leaves this module, never the secret key.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import quote

_ALGORITHM = "AWS4-HMAC-SHA256"
_NO_BODY = hashlib.sha256(b"").hexdigest()
_SIGNED_HEADERS = "host;x-amz-content-sha256;x-amz-date"


def encode_path(path: str) -> str:
    """S3 paths are encoded once and never normalized."""
    return quote(path, safe="/-_.~")


def encode_query(parameters: Mapping[str, str]) -> str:
    pairs = sorted(
        (quote(name, safe="-_.~"), quote(value, safe="-_.~")) for name, value in parameters.items()
    )
    return "&".join(f"{name}={value}" for name, value in pairs)


def signed_headers(
    *,
    host: str,
    encoded_path: str,
    encoded_query: str,
    region: str,
    access_key_id: str,
    secret_access_key: str,
    now: datetime,
) -> dict[str, str]:
    """The headers of the request; path and query must be sent exactly as given here."""
    moment = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    scope = f"{moment[:8]}/{region}/s3/aws4_request"
    canonical = "\n".join(
        [
            "GET",
            encoded_path,
            encoded_query,
            f"host:{host}",
            f"x-amz-content-sha256:{_NO_BODY}",
            f"x-amz-date:{moment}",
            "",
            _SIGNED_HEADERS,
            _NO_BODY,
        ]
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    signature = _digest(
        _signing_key(secret_access_key, moment[:8], region),
        f"{_ALGORITHM}\n{moment}\n{scope}\n{digest}",
    ).hex()
    return {
        "Host": host,
        "x-amz-content-sha256": _NO_BODY,
        "x-amz-date": moment,
        "Authorization": (
            f"{_ALGORITHM} Credential={access_key_id}/{scope}, "
            f"SignedHeaders={_SIGNED_HEADERS}, Signature={signature}"
        ),
    }


def _signing_key(secret: str, day: str, region: str) -> bytes:
    key = f"AWS4{secret}".encode()
    for part in (day, region, "s3", "aws4_request"):
        key = _digest(key, part)
    return key


def _digest(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()
