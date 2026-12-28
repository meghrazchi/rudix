"""Plugs the Dynamics 365 adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.dynamics_365.adapter import DynamicsConnectorAdapter
from app.domains.connectors.providers.dynamics_365.registration import PROVIDER_KEY

ADAPTER = DynamicsConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
