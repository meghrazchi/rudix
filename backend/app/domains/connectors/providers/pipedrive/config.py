"""The connection's settings, checked before anything is sent."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.core.egress_guard import check_url_syntax
from app.domains.connectors.providers.pipedrive.registration import OBJECT_TYPES
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

# One company label below pipedrive.com; Pipedrive's own hosts are no company.
_HOST = re.compile(r"(?!(?:oauth|www|api)\.)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.pipedrive\.com")


def company_origin(value: Any) -> str:
    """``https://<company>.pipedrive.com`` from the token answer, or ConnectorAuthError."""
    try:
        parts = urlsplit(str(value or ""))
        port = parts.port
    except ValueError:
        raise ConnectorAuthError("Pipedrive company address is not valid") from None
    if not (
        parts.scheme == "https"
        and port is None
        and "@" not in parts.netloc
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
        and _HOST.fullmatch(parts.netloc)
    ):
        raise ConnectorAuthError("Pipedrive company address is missing; connect again")
    return check_url_syntax(f"https://{parts.netloc}", target="webhook", require_https=True)


@dataclass(frozen=True)
class PipedriveConfig:
    token: str = field(repr=False)
    origin: str
    objects: tuple[str, ...]
    include_notes: bool
    include_files: bool

    @classmethod
    def parse(cls, credential: dict[str, Any]) -> PipedriveConfig:
        token = str(credential.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Pipedrive credential has no access token")
        chosen = credential.get("objects") or list(OBJECT_TYPES)
        if not isinstance(chosen, list) or any(name not in OBJECT_TYPES for name in chosen):
            raise ConnectorContentError("Pipedrive setting 'objects' names an unsupported object")
        notes, files = credential.get("include_notes"), credential.get("include_files")
        return cls(
            token=token,
            origin=company_origin(credential.get("api_domain")),
            objects=tuple(name for name in OBJECT_TYPES if name in chosen),
            include_notes=notes is None or bool(notes),
            include_files=files is None or bool(files),
        )
