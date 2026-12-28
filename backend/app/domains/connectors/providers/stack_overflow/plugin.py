"""Plugs the Stack Overflow Internal adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.stack_overflow.adapter import StackOverflowConnectorAdapter
from app.domains.connectors.providers.stack_overflow.registration import PROVIDER_KEY

ADAPTER = StackOverflowConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
