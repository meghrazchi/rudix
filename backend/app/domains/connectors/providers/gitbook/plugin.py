"""Plugs the GitBook adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.gitbook.adapter import GitBookConnectorAdapter
from app.domains.connectors.providers.gitbook.registration import PROVIDER_KEY

ADAPTER = GitBookConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
