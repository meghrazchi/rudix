"""Azure Storage error answers to connector errors.

https://learn.microsoft.com/en-us/rest/api/storageservices/common-rest-api-error-codes
https://learn.microsoft.com/en-us/rest/api/storageservices/blob-service-error-codes
"""

from __future__ import annotations

from collections.abc import Mapping

from app.domains.connectors.providers.azure_blob_storage.listing import parse_xml
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

# Azure names no time with "Server Busy"; its limits count per second.
BUSY_SECONDS = 30
_REFUSED = frozenset(
    {"AuthenticationFailed", "InvalidAuthenticationInfo", "NoAuthenticationInformation"}
)
_NO_CONTAINER = frozenset({"ContainerNotFound", "ContainerBeingDeleted", "ContainerDisabled"})


def error_for(
    status: int, headers: Mapping[str, str], body: bytes, *, reading_blob: bool
) -> Exception:
    code = headers.get("x-ms-error-code") or _code(body)
    if code == "ServerBusy" or status == 429:
        return ConnectorRateLimitError(
            "Azure Blob Storage asks for fewer requests",
            retry_after_seconds=parse_retry_after(headers, default_seconds=BUSY_SECONDS),
        )
    # A redirect is never followed: the SAS is for this host only.
    if status >= 500 or status == 408 or status < 400:
        return ConnectorProviderUnavailableError(
            f"Azure Blob Storage answered with status {status}"
        )
    if code in _REFUSED or status == 401:
        return ConnectorAuthError(
            "Azure refused the SAS: it has expired, was revoked, or is not complete. "
            "Connect again with a new SAS URL"
        )
    if code == "KeyBasedAuthenticationNotPermitted":
        return ConnectorAuthError(
            "The storage account refuses a SAS made with an account key; "
            "create one with a user delegation key"
        )
    if code in _NO_CONTAINER:
        return ConnectorPermissionError("The Azure container does not exist or is disabled")
    if reading_blob:
        # Gone since the listing, archived, closed on its own, or under a key of the customer.
        return ConnectorContentError(f"The Azure file cannot be read (status {status})")
    if status == 403:
        return ConnectorPermissionError(
            "Azure does not let this SAS list the files; check its permissions, allowed IP "
            "addresses, and the network rules of the storage account"
        )
    return ConnectorPermissionError(f"Azure Blob Storage rejected the request (status {status})")


def _code(body: bytes) -> str:
    root = parse_xml(body)
    return (root.findtext("Code") or "") if root is not None and root.tag == "Error" else ""
