"""S3 error answers to connector errors.

https://docs.aws.amazon.com/AmazonS3/latest/API/API_Error.html
"""

from __future__ import annotations

from collections.abc import Mapping

from app.domains.connectors.providers.amazon_s3.config import REGIONS
from app.domains.connectors.providers.amazon_s3.listing import parse_xml
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

# S3 names no time with "Slow Down"; its limits pass within seconds to minutes.
SLOW_DOWN_SECONDS = 60
_KEY_REFUSED = frozenset(
    {
        "AccountProblem",
        "ExpiredToken",
        "InvalidAccessKeyId",
        "InvalidSecurity",
        "InvalidToken",
        "NotSignedUp",
        "SignatureDoesNotMatch",
    }
)
_SLOW_DOWN = frozenset({"SlowDown", "TooManyRequests"})
_TEMPORARY = frozenset({"InternalError", "RequestTimeout", "TemporaryRedirect"})
_OTHER_REGION = frozenset(
    {"AuthorizationHeaderMalformed", "IllegalLocationConstraintException", "PermanentRedirect"}
)


def error_for(
    status: int, headers: Mapping[str, str], body: bytes, *, reading_object: bool
) -> Exception:
    root = parse_xml(body)
    code = (root.findtext("Code") or "") if root is not None and root.tag == "Error" else ""
    if code in _SLOW_DOWN or status == 429:
        return ConnectorRateLimitError(
            "Amazon S3 asks for fewer requests",
            retry_after_seconds=parse_retry_after(headers, default_seconds=SLOW_DOWN_SECONDS),
        )
    if code == "RequestTimeTooSkewed":
        return ConnectorProviderUnavailableError(
            "Amazon S3 refused the request because the clock of this server is wrong"
        )
    if code in _TEMPORARY or status >= 500 or status == 408:
        return ConnectorProviderUnavailableError(f"Amazon S3 answered with status {status}")
    if code in _KEY_REFUSED or status == 401:
        return ConnectorAuthError("AWS refused the access key; connect again with a valid key")
    if code in _OTHER_REGION or 300 <= status < 400:
        return _other_region(headers.get("x-amz-bucket-region", ""))
    if code == "NoSuchBucket":
        return ConnectorPermissionError("The Amazon S3 bucket does not exist")
    if reading_object:
        return _object_error(status, code)
    if status == 403:
        return ConnectorPermissionError(
            "The AWS access key may not list the bucket or folder (s3:ListBucket)"
        )
    return ConnectorPermissionError("Amazon S3 rejected the request")


def _other_region(region: str) -> ConnectorPermissionError:
    # The header is only repeated when it is a region we know.
    where = f": {region}" if region in REGIONS else ""
    return ConnectorPermissionError(f"The Amazon S3 bucket is in another AWS region{where}")


def _object_error(status: int, code: str) -> Exception:
    if code in ("AccessDenied", "AllAccessDisabled"):
        return ConnectorPermissionError(
            "The AWS access key may not read the file (s3:GetObject, or kms:Decrypt for its key)"
        )
    # Gone since the listing, archived, or encrypted with a key of the customer.
    return ConnectorContentError(f"The Amazon S3 file cannot be read (status {status})")
