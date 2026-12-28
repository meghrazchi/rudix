"""Plugs the DocuSign adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.docusign.adapter import DocuSignAdapter
from app.domains.connectors.providers.docusign.registration import PROVIDER_KEY

ADAPTER = DocuSignAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
