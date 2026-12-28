"""The SAS URL an admin pastes: where it points and what it may do, checked before any call.

A SAS (shared access signature) says itself what it opens, and Azure signs these values. So
Rudix can refuse one that writes or deletes without trying it. Messages never repeat a part of it.

https://learn.microsoft.com/en-us/rest/api/storageservices/create-service-sas
https://learn.microsoft.com/en-us/rest/api/storageservices/create-account-sas
https://learn.microsoft.com/en-us/rest/api/storageservices/create-user-delegation-sas
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, quote

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

# An account name is 3 to 24 letters and digits. Public cloud, US Government, China, and the
# public cloud with a DNS zone in the name; own domains are refused.
_HOST = (
    r"[a-z0-9]{3,24}\.(?:blob\.core\.(?:windows\.net|usgovcloudapi\.net|chinacloudapi\.cn)"
    r"|z[0-9]{1,2}\.blob\.storage\.azure\.net)"
)
SAS_URL_PATTERN = rf"https://({_HOST})(?:/([a-z0-9\-]{{3,63}}))?/?\?([!\x22$-~]+)"
MAX_SAS_URL = 4096
_SAS_URL = re.compile(SAS_URL_PATTERN)
_CONTAINER = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

_NEEDED = frozenset({"sv", "se", "sp", "sig"})
# Everything that narrows a SAS or belongs to its signature. Any other parameter would change
# the requests of Rudix, or needs something that Rudix does not send.
_KNOWN = _NEEDED | {
    *("sr", "ss", "srt", "st", "sip", "spr", "ses"),
    *("skoid", "sktid", "skt", "ske", "sks", "skv", "saoid", "suoid", "scid"),
}


@dataclass(frozen=True)
class Sas:
    host: str
    # The only container it is for, or None when it opens all of the account.
    container: str | None
    parameters: tuple[tuple[str, str], ...] = field(repr=False)
    expires_at: datetime

    def opens(self, container: str) -> bool:
        return self.container in (None, container)

    def query(self) -> str:
        return "&".join(f"{name}={quote(value, safe='')}" for name, value in self.parameters)


def is_container_name(value: str) -> bool:
    """The documented rules: always one plain path segment. System containers ($web) are not."""
    return 3 <= len(value) <= 63 and _CONTAINER.fullmatch(value) is not None


def parse_sas(credential: dict[str, Any]) -> Sas:
    account = credential.get("service_account_json")
    url = account.get("sas_url") if isinstance(account, dict) else None
    if not isinstance(url, str) or not url.strip():
        raise ConnectorAuthError("Azure Blob Storage is not connected; connect with a SAS URL")
    match = _SAS_URL.fullmatch(url.strip())
    if match is None:
        raise ConnectorAuthError("This is not the SAS URL of an Azure container or storage account")
    host, container, query = match[1], match[2], match[3]
    if container is not None and not is_container_name(container):
        raise ConnectorAuthError("The container name in the SAS URL is not valid")
    pairs = parse_qsl(query, keep_blank_values=True)
    values = dict(pairs)
    if "si" in values:
        # Its permissions are kept in Azure, where a read-only SAS cannot see them.
        raise ConnectorPermissionError(
            "This SAS uses a stored access policy, so Rudix cannot check that it is read-only; "
            "create one without a policy"
        )
    if len(values) != len(pairs) or not set(values) <= _KNOWN:
        raise ConnectorPermissionError("The SAS URL has parameters that Rudix does not support")
    if any(not values.get(name) for name in _NEEDED):
        raise ConnectorAuthError("The SAS URL is not complete; copy all of it")
    _check_what_it_opens(values, container)
    if set(values["sp"]) != {"r", "l"}:
        raise ConnectorPermissionError(
            "The SAS must have the permissions Read and List and no other; create a new one"
        )
    # The key behind a user delegation SAS has an end of its own.
    ends = min(_moment(values[name]) for name in ("se", "ske") if name in values)
    if ends <= datetime.now(UTC):
        raise ConnectorAuthError("The SAS has expired; connect again with a new SAS URL")
    return Sas(host=host, container=container, parameters=tuple(pairs), expires_at=ends)


def _check_what_it_opens(values: dict[str, str], container: str | None) -> None:
    if values.get("sr") == "c" and container and not {"ss", "srt"} & set(values):
        return
    if "sr" in values:
        raise ConnectorPermissionError(
            "The SAS must be for a whole container, not for a file or a folder"
        )
    types = set(values.get("srt", ""))
    if values.get("ss") != "b" or not {"c", "o"} <= types <= {"s", "c", "o"}:
        raise ConnectorPermissionError(
            "A SAS for a storage account must allow the Blob service only, "
            "with the resource types Service, Container, and Object"
        )
    if container is None and "s" not in types:
        raise ConnectorPermissionError(
            "The SAS cannot list the containers; allow the resource type Service, too"
        )


def _moment(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ConnectorAuthError("The SAS URL is not complete; copy all of it") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
