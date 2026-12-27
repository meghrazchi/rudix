"""The connection's Wrike settings and host, checked before any request is made."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

# The data centers Wrike documents. The token answer names one of them.
HOSTS = frozenset({"www.wrike.com", "app-us2.wrike.com", "app-eu.wrike.com"})
MAX_LOCATIONS = 100
_ID = re.compile(r"[A-Za-z0-9_:=.-]{1,256}")


def is_id(value: object) -> bool:
    """An id that is safe inside a path. A run of dots would change the path."""
    return isinstance(value, str) and _ID.fullmatch(value) is not None and bool(value.strip("."))


def checked_host(credential: Mapping[str, Any]) -> str:
    host = credential.get("host")
    if not isinstance(host, str) or host not in HOSTS:
        raise ConnectorAuthError("Wrike did not name one of its data centers; connect again")
    return host


@dataclass(frozen=True)
class WrikeSettings:
    locations: tuple[str, ...]
    include_attachments: bool
    trust_inherited_sharing: bool
    open_public_spaces: bool

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> WrikeSettings:
        """Settings of a run; a job for one source syncs only that location."""
        raw = [provider_source_id] if provider_source_id else config.get("locations")
        chosen = list(raw) if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("Choose at least one Wrike space, folder or project")
        if len(chosen) > MAX_LOCATIONS:
            raise ConnectorContentError(
                f"At most {MAX_LOCATIONS} Wrike locations fit in one connection"
            )
        if not all(is_id(entry) for entry in chosen):
            raise ConnectorContentError("A Wrike location is not valid; choose it from the list")
        flags = {}
        for name, default in (
            ("include_attachments", True),
            ("trust_inherited_sharing", False),
            ("open_public_spaces", False),
        ):
            value = config.get(name, default)
            if not isinstance(value, bool):
                raise ConnectorContentError("A Wrike on or off setting has another value")
            flags[name] = value
        return cls(locations=tuple(sorted(set(chosen))), **flags)

    def fingerprint(self, host: str) -> str:
        """Changes when another set of items or readers would be synced."""
        return hash_dict(
            [
                host,
                list(self.locations),
                self.include_attachments,
                self.trust_inherited_sharing,
                self.open_public_spaces,
            ]
        )[:16]
