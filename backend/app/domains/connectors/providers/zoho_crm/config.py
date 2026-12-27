"""The connection's settings, checked before anything is sent."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.zoho_crm.registration import DATA_CENTERS, OBJECT_TYPES
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

# Setting -> the module's name in the API.
MODULES = {"deals": "Deals", "accounts": "Accounts", "leads": "Leads", "solutions": "Solutions"}


@dataclass(frozen=True)
class ZohoConfig:
    token: str = field(repr=False)
    origin: str
    web: str
    # Names of the API, always in the same order.
    modules: tuple[str, ...]
    include_notes: bool

    @classmethod
    def parse(cls, credential: dict[str, Any]) -> ZohoConfig:
        token = str(credential.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Zoho CRM credential has no access token")
        center = DATA_CENTERS.get(str(credential.get("zoho_domain") or ""))
        if center is None:
            raise ConnectorAuthError("Zoho CRM setting 'zoho_domain' is not a Zoho data center")
        origin, web = center
        # The token only ever goes to the one address Zoho documents for this data center.
        if credential.get("api_domain") != origin:
            raise ConnectorAuthError(
                "The sign-in belongs to another Zoho address than the chosen one; connect again"
            )
        chosen = credential.get("objects") or list(OBJECT_TYPES)
        if not isinstance(chosen, list) or any(name not in OBJECT_TYPES for name in chosen):
            raise ConnectorContentError("Zoho CRM setting 'objects' names an unsupported object")
        notes = credential.get("include_notes")
        return cls(
            token=token,
            origin=origin,
            web=web,
            modules=tuple(MODULES[name] for name in OBJECT_TYPES if name in chosen),
            include_notes=notes is None or bool(notes),
        )

    @property
    def memory_key(self) -> str:
        """Another sign-in, address, or choice never finds what was remembered before."""
        material = "\n".join((self.token, self.origin, *self.modules, str(self.include_notes)))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()
