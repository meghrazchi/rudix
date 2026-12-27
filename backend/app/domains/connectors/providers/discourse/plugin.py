"""Plugs the Discourse adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.discourse.adapter import DiscourseConnectorAdapter
from app.domains.connectors.providers.discourse.registration import PROVIDER_KEY

ADAPTER = DiscourseConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
